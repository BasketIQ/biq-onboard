"""Team CRUD endpoints (org-registry teams, not per-coach season-plan teams)."""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from biq_core.org import Team, ensure_player_ids
from biq_core.org.catalog import build_team_catalog
from biq_core.roles import effective_capabilities
from pydantic import BaseModel, ConfigDict, Field

from .. import org, team_authority
from ..auth import _is_break_glass_admin, require_admin_acting, session_user
from ..migrate_staff import migrate_club
from ..models import TeamCreate, TeamUpdate
from ..onboarding import seed_club_team_catalog
from ..auth import _resolve_acting_identity

router = APIRouter(prefix="/clubs/{club_id}/teams")
# Mounted alongside `router` at /api/admin — club-scoped endpoints that are
# about the team catalog but not under the /teams path itself.
club_router = APIRouter(prefix="/clubs/{club_id}")


class CatalogueChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=140, pattern=r"\S")


class CatalogueSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    teams: list[CatalogueChoice] = Field(min_length=1, max_length=25)


def _s2s_secret() -> str | None:
    """Return the configured S2S secret, or None when S2S is disabled."""
    return os.environ.get("BIQ_ONBOARD_S2S_SECRET") or None


def _players_json(team) -> list[dict]:
    """Serialize ``Team.players`` (biq-core TeamPlayer rows) for the API."""
    return [
        {"name": p.name, "number": p.number, "player_id": p.player_id}
        for p in team.players
    ]


def _resolve_roster_players(payload_players, registry, club_id: str) -> list:
    """Build ``TeamPlayer`` rows with stable ``player_id`` identity.

    Scouting roster identity (biq-core 0.25.0, PD-2):
    - a ``player_id`` already present in a roster of THIS club is accepted —
      same team = preserve, another team of the club = link;
    - any other incoming id is rejected (foreign club or invented) with
      422 ``unknown_player_id``;
    - duplicated ids within the roster are rejected with 422
      ``duplicate_player_id``;
    - rows without an id get a fresh ``pl_<16 hex>`` — that includes legacy
      rows, which are identified lazily on their next write.
    """
    from biq_core.org import TeamPlayer, ensure_player_ids

    known = {
        p.player_id
        for t in registry.list_teams(club_id)
        for p in t.players
        if p.player_id
    }
    players = []
    for p in payload_players:
        if p.player_id is not None and p.player_id not in known:
            raise HTTPException(status_code=422, detail="unknown_player_id")
        players.append(
            TeamPlayer(name=p.name, number=p.number, player_id=p.player_id)
        )
    try:
        return ensure_player_ids(players)
    except ValueError:
        raise HTTPException(status_code=422, detail="duplicate_player_id")


def _nullable(value: str | None) -> str | None:
    """Map ``""`` to ``None`` — an explicit empty value clears the field."""
    return value if value != "" else None


def _require_teams_manage(request: Request, club_id: str) -> str:
    """Authorize team-catalog management, resolving identity from S2S or session.

    F12: Accepts ``club.admin`` (administrator) OR ``club.teams.manage``
    (administrator + Sports Director). This is deliberately separate from
    ``require_admin`` so the broader ``roles.manage`` gate is not loosened
    for non-team endpoints.

    S2S mode (C2): when a valid S2S bearer token is present, identity comes
    from the asserted headers (X-BIQ-Acting-User-Id / X-BIQ-Acting-Email),
    not the local session. This is required for the BFF proxy path
    (browser → biq-app → biq-onboard) where the proxy forwards identity
    via headers, not cookies.

    Standalone mode: falls back to ``session_user()`` when no S2S secret
    is configured.
    """
    secret = _s2s_secret()
    if secret:
        # S2S mode: resolve identity from headers (fail-closed on bad token)
        user_id, _email = _resolve_acting_identity(request)
        if _is_break_glass_admin(user_id):
            return user_id
        caps = effective_capabilities(user_id, f"club:{club_id}", org.get_roles())
        if "club.admin" not in caps and "club.teams.manage" not in caps:
            raise HTTPException(
                status_code=403,
                detail=f"team-catalog management requires club.admin or club.teams.manage for club {club_id}",
            )
        return user_id

    # Standalone mode — local session
    user = session_user(request)
    if _is_break_glass_admin(user):
        return user
    caps = effective_capabilities(user, f"club:{club_id}", org.get_roles())
    if "club.admin" not in caps and "club.teams.manage" not in caps:
        raise HTTPException(
            status_code=403,
            detail=f"team-catalog management requires club.admin or club.teams.manage for club {club_id}",
        )
    return user


@router.post("")
def create_team(club_id: str, payload: TeamCreate, request: Request) -> dict:
    actor = _require_teams_manage(request, club_id)

    registry = org.get_registry()
    # competitive_level/players are only passed when the caller sent them —
    # under the registry's partial-write contract an omitted field means
    # "leave alone", so a create against an existing id cannot silently
    # clear a stored level or roster.
    extra = {}
    if payload.competitive_level is not None:
        extra["competitive_level"] = payload.competitive_level
    if payload.players is not None:
        extra["players"] = _resolve_roster_players(payload.players, registry, club_id)
    if payload.staff_user_ids is not None:
        extra["staff_user_ids"] = payload.staff_user_ids
    team = Team(
        id=payload.id,
        club_id=club_id,
        name=payload.name,
        category=_nullable(payload.category),
        gender=_nullable(payload.gender),
        label=payload.label,
        **extra,
    )
    team_authority.upsert(actor, club_id, [team.model_dump(mode="json", exclude_unset=True)])
    return {"ok": True, "team": {"id": team.id, "name": team.name}}


@router.get("")
def list_teams(club_id: str, request: Request) -> dict:
    _require_teams_manage(request, club_id)
    registry = org.get_registry()
    teams = registry.list_teams(club_id)
    return {
        "teams": [
            {
                "id": t.id,
                "club_id": t.club_id,
                "name": t.name,
                "category": t.category,
                "gender": t.gender,
                "label": t.label,
                "timezone": t.timezone,
                "staff_user_ids": t.staff_user_ids,
                "archived": t.archived,
                "competitive_level": t.competitive_level,
                "players": _players_json(t),
                "roster_hash": team_authority.roster_hash(t.players),
            }
            for t in teams
        ],
        "total": len(teams),
    }


# team_<slug>_<category>[_<cohort>]_<gender> — category slugs from
# biq_core.org.catalog.CATEGORIES; cohort only for cohorted categories.
_CATALOG_TEAM_ID_RE = re.compile(
    r"^team_(.+)_(babybasket|prebenjamin|benjamin|alevin|infantil|cadete|junior|senior|veteranos)"
    r"(?:_\d+)?_[mfx]$"
)


def _catalog_slug(club_id: str, teams: list, job: dict | None) -> str:
    """Recover the catalog slug (team-id namespace) the club was seeded under.

    Self-service clubs seed under ``club_id``; admin-onboarded clubs may use a
    distinct slug (``onboard_club``'s ``slug`` param). Order of recovery: the
    recorded ``catalog_slug`` on the last seeding job (survives a zero-team
    state), then an existing team id — the greedy ``(.+)`` keeps working when
    the slug itself contains a category word (``team_mi_senior_club_senior_m``
    → ``mi_senior_club``) — then ``club_id`` (the self-service convention,
    covering pre-tracking clubs like the reported zero-team incident).
    """
    if job and job.get("catalog_slug"):
        return job["catalog_slug"]
    for t in teams:
        m = _CATALOG_TEAM_ID_RE.match(t.id)
        if m:
            return m.group(1)
    return club_id


@club_router.get("/team-seeding")
def get_team_seeding(club_id: str, request: Request) -> dict:
    """Return the club's team-seeding job status, ``null`` if it never ran.

    Same response-shape convention as ``GET /clubs/{club_id}/theme``; same
    capability gate as team CRUD (``club.admin`` or ``club.teams.manage``).
    """
    _require_teams_manage(request, club_id)
    club = org.get_registry().get_club(club_id)
    if club is None:
        raise HTTPException(status_code=404, detail="club not found")
    job = club.team_seeding_job
    return {"ok": True, "team_seeding_job": job if job and job.get("status") else None}


@router.get("/catalogue")
def get_team_catalogue(club_id: str, request: Request) -> dict:
    """Locale-neutral descriptors; UI creates editable, localized name drafts."""
    _require_teams_manage(request, club_id)
    registry = org.get_registry()
    club = registry.get_club(club_id)
    if club is None:
        raise HTTPException(404, "club_not_found")
    slug = _catalog_slug(club_id, registry.list_teams(club_id), club.team_seeding_job)
    season = registry.get_season()
    year = int(season.split("/")[0]) if season else datetime.now(UTC).year
    return {"items": [
        {key: row[key] for key in ("id", "category", "gender", "label")}
        for row in build_team_catalog(slug, year)
    ], "limit": 25}


@router.post("/reseed", dependencies=[Depends(_require_teams_manage)])
def reseed_teams(club_id: str, payload: CatalogueSelection, request: Request) -> dict:
    """An explicit selection of up to 25 teams, committed atomically by App."""
    actor = _require_teams_manage(request, club_id)
    registry = org.get_registry()
    club = registry.get_club(club_id)
    if club is None:
        raise HTTPException(status_code=404, detail="club not found")

    from .onboarding_flow import _current_season_year

    slug = _catalog_slug(club_id, registry.list_teams(club_id), club.team_seeding_job)
    season_str = registry.get_season()
    season_year = (
        int(season_str.split("/")[0]) if season_str else _current_season_year()
    )
    try:
        written = seed_club_team_catalog(
            registry, club_id, slug, season_year, actor_user_id=actor,
            selection=[row.model_dump() for row in payload.teams],
        )
    except HTTPException:
        raise
    except Exception as exc:
        # The helper already persisted the failed job — surface it as a hard
        # error so the caller knows the retry did not succeed; the durable
        # state stays queryable via GET .../team-seeding.
        raise HTTPException(
            status_code=503, detail="club_team_authority_unavailable"
        ) from exc
    return {
        "ok": True,
        "teams_written": written,
        "team_seeding_job": registry.get_club(club_id).team_seeding_job,
    }


@router.put("/{team_id}")
def update_team(club_id: str, team_id: str, payload: TeamUpdate, request: Request) -> dict:
    actor = _require_teams_manage(request, club_id)

    registry = org.get_registry()
    existing = registry.get_team(club_id, team_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="team not found")

    # Send only changed fields: an old read must not undo a concurrent archive.
    patch = {"id": team_id, "club_id": club_id, **{
        key: value for key, value in payload.model_dump(exclude_unset=True).items()
        if value is not None
    }}
    for key in ("category", "gender"):
        if key in patch:
            patch[key] = _nullable(patch[key])
    if payload.expected_roster_hash is not None and payload.players is None:
        raise HTTPException(422, "invalid_team")
    if payload.players is not None:
        patch["players"] = [player.model_dump(mode="json")
                            for player in _resolve_roster_players(payload.players, registry, club_id)]
    result = team_authority.upsert(actor, club_id, [patch])
    team = Team.model_validate(result["teams"][0])
    return {
        "ok": True,
        "team": {
            "id": team.id,
            "name": team.name,
            "category": team.category,
            "gender": team.gender,
            "label": team.label,
            "timezone": team.timezone,
            "staff_user_ids": team.staff_user_ids,
            "competitive_level": team.competitive_level,
            "players": _players_json(team),
            "roster_hash": team_authority.roster_hash(team.players),
        },
    }


@router.delete("/{team_id}")
def delete_team(club_id: str, team_id: str, request: Request) -> dict:
    _require_teams_manage(request, club_id)
    from ..onboarding import _delete_team_safe

    registry = org.get_registry()
    _delete_team_safe(registry, club_id, team_id)
    return {"ok": True, "team_id": team_id}


@router.put("/{team_id}/archive")
def archive_team(club_id: str, team_id: str, request: Request) -> dict:
    """Archive or unarchive a team (business remediation B).

    Sets archived=true on the team. Archived teams have their future
    operational occurrences and actions cancelled by the OEE engine.
    """
    actor = _require_teams_manage(request, club_id)

    registry = org.get_registry()
    existing = registry.get_team(club_id, team_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="team not found")

    team_authority.upsert(actor, club_id, [{"id": team_id, "club_id": club_id, "archived": True}])
    return {"ok": True, "team_id": team_id, "archived": True}


@router.put("/{team_id}/unarchive")
def unarchive_team(club_id: str, team_id: str, request: Request) -> dict:
    """Unarchive a team — resume normal operational reconciliation."""
    actor = _require_teams_manage(request, club_id)

    registry = org.get_registry()
    existing = registry.get_team(club_id, team_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="team not found")

    team_authority.upsert(actor, club_id, [{"id": team_id, "club_id": club_id, "archived": False}])
    return {"ok": True, "team_id": team_id, "archived": False}


@router.post("/migrate-staff")
def migrate_staff(club_id: str, request: Request) -> dict:
    """One-shot membership migration (OEE-1c · A4).

    Seeds ``Team.staff_user_ids`` from the current per-coach ``team_ids``
    selections. Idempotent: only adds users not already in
    ``staff_user_ids``; running it twice produces the same membership.
    """
    actor = require_admin_acting(request, club_id)
    return {"ok": True, "summary": migrate_club(club_id, actor)}


@router.post("/migrate-player-ids")
def migrate_player_ids(club_id: str, request: Request, dry_run: bool = True) -> dict:
    """Backfill stable roster ids (biq-core 0.25.0 ``TeamPlayer.player_id``).

    Assigns ``pl_<16 hex>`` ids to roster rows that lack one, team by team.
    ``dry_run`` defaults to True — run it first to see the counts; a second
    real run reports zero changes (idempotent). Each write touches only
    ``players``: the partial ``Team`` (``exclude_unset`` merge) preserves
    every other field. Logs counts only — never player names.
    """
    actor = require_admin_acting(request, club_id)

    registry = org.get_registry()
    teams_scanned = teams_changed = rows_assigned = rows_already_identified = 0
    for team in registry.list_teams(club_id):
        teams_scanned += 1
        missing = sum(1 for p in team.players if not p.player_id)
        rows_already_identified += len(team.players) - missing
        if not missing:
            continue
        teams_changed += 1
        rows_assigned += missing
        if dry_run:
            continue
        team_authority.upsert(actor, club_id, [{
            "id": team.id, "club_id": club_id,
            "players": [player.model_dump(mode="json")
                        for player in ensure_player_ids(list(team.players))],
        }])
    summary = {
        "teams_scanned": teams_scanned,
        "teams_changed": teams_changed,
        "rows_assigned": rows_assigned,
        "rows_already_identified": rows_already_identified,
    }
    print(
        f"migrate-player-ids club={club_id} dry_run={dry_run} "
        f"teams_scanned={teams_scanned} teams_changed={teams_changed} "
        f"rows_assigned={rows_assigned} rows_known={rows_already_identified}"
    )
    return {"ok": True, "dry_run": dry_run, **summary}
