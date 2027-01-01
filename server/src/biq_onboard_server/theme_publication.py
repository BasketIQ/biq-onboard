"""biq-theme v1. Transactional adapter for the existing club records."""
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

class RevisionConflict(Exception):
    pass

def published_change(original, changes):
    """Describe only display changes. Never archive job metadata, URLs of tasks or tokens of admission."""
    if 'theme' not in changes or original.get('theme') == changes['theme']:
        return None
    return {'version': 1, 'recordedAt': datetime.now(timezone.utc),
            'before': deepcopy(original.get('theme')),
            'status': (changes.get('theme') or {}).get('status', 'removed')}

def check_revision(expected, current):
    if current is None or any(current.get(key) != expected.get(key) for key in ('theme', 'theme_job')):
        raise RevisionConflict()

def persist(db, ref, expected, changes):
    from google.cloud import firestore
    transaction = db.transaction()
    history = ref.collection('theme_revisions_v1').document(uuid4().hex)
    @firestore.transactional
    def write(tx):
        current = ref.get(transaction=tx).to_dict()
        check_revision(expected, current)
        event = published_change(current, changes)
        if event is not None:
            tx.create(history, event)
        tx.update(ref, changes)
    write(transaction)

class ThemeStore:
    """One request, one comparison snapshot. Keep the existing club document readable."""
    def __init__(self, registry):
        self.registry = registry
        self.expected = None
        self.scope = None

    def get_club(self, club_id):
        club = self.registry.get_club(club_id)
        if club is not None:
            self.scope = club_id
            self.expected = {k:deepcopy(getattr(club,k,None)) for k in ('theme','theme_job')}
        return club

    def merge_club_fields(self, club_id, changes):
        if self.scope != club_id or set(changes) - {'theme', 'theme_job'}:
            raise ValueError('theme scope mismatch')
        if hasattr(self.registry, '_club_ref'):
            try:
                persist(self.registry._db, self.registry._club_ref(club_id), self.expected, changes)
            except RevisionConflict as exc:
                from fastapi import HTTPException
                raise HTTPException(409, 'Theme changed. Reload before continuing.') from exc
        else:
            self.registry.merge_club_fields(club_id, changes)
        self.expected.update(deepcopy(changes))
