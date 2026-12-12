"""GitHub Actions entry point. Never print provider responses or recipient data."""

import base64
import hmac
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from functools import partial

from . import mail
from .plan import InviteError, approval_code, deliver, make_plan, summary
from .play import resolve_play

_CLOUD_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
_PLAY_SCOPE = "https://www.googleapis.com/auth/androidpublisher"
_RETRY_WINDOW = timedelta(hours=22)


class GCSLedger:
    """Immutable reservation and sent markers. Keys are HMACs, never addresses."""

    def __init__(self, bucket, environment):
        self.bucket = bucket
        self.prefix = f"tester-invites/v1/{environment}/"

    def reserve(self, identity: str, payload: str) -> str:
        from google.api_core.exceptions import PreconditionFailed

        if self.bucket.blob(self.prefix + identity + ".sent").exists(timeout=10):
            return "already_sent"
        record = self.bucket.blob(self.prefix + identity + ".pending")
        try:
            record.upload_from_string(payload, if_generation_match=0, timeout=10)
        except PreconditionFailed:
            record.reload(timeout=10)
            age = datetime.now(timezone.utc) - record.time_created
            if (not timedelta(0) <= age < _RETRY_WINDOW
                    or not hmac.compare_digest(record.download_as_text(timeout=10), payload)):
                return "pending"
        return "send"

    def complete(self, identity: str) -> None:
        from google.api_core.exceptions import PreconditionFailed

        marker = self.bucket.blob(self.prefix + identity + ".sent")
        try:
            marker.upload_from_string("sent", if_generation_match=0, timeout=10)
        except PreconditionFailed:
            pass


def _session(scope: str):
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=[scope])
    return AuthorizedSession(credentials)


def _secret(session, variable: str) -> bytes:
    name = os.environ.get(variable, "")
    if not re.fullmatch(r"projects/[a-z0-9-]+/secrets/[A-Z0-9_]+/versions/[1-9][0-9]*", name):
        raise InviteError("missing_or_unpinned_secret_reference")
    response = session.get(f"https://secretmanager.googleapis.com/v1/{name}:access", timeout=10)
    response.raise_for_status()
    return base64.b64decode(response.json()["payload"]["data"], validate=True)


def _asc_client(secret: dict):
    import httpx
    import jwt

    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {"iss": secret["issuer_id"], "iat": now, "exp": now + timedelta(minutes=10),
         "aud": "appstoreconnect-v1"},
        secret["private_key"], algorithm="ES256", headers={"kid": secret["key_id"]},
    )
    return httpx.Client(headers={"Authorization": f"Bearer {token}"}, trust_env=False)


def _resolve(platform, environment, version, channel, recipients, *, cloud):
    if platform == "ios":
        from . import testflight as ios

        expected_bundle = "com.chispahoop.app" + (".staging" if environment == "staging" else "")
        targets = {environment: ios.TestFlightTarget(
            app_id=channel["app_id"], bundle_id=expected_bundle, group_id=channel["group_id"],
        )}
        credentials = json.loads(_secret(cloud, "INVITE_ASC_SECRET"))
        with _asc_client(credentials) as client:
            try:
                return ios.resolve(environment, version, targets=targets, recipients=recipients, client=client)
            except ios.TestFlightResolutionError as error:
                raise InviteError(error.code) from None
    with _session(_PLAY_SCOPE) as session:
        def get_json(url):
            response = session.get(url, timeout=10, allow_redirects=False)
            response.raise_for_status()
            return response.json()

        return resolve_play(environment, version, verified_version=channel["version"],
                            verified_name=channel.get("name"), get_json=get_json)


def run() -> int:
    environment = os.environ.get("INVITE_ENVIRONMENT", "staging")
    platform = os.environ.get("INVITE_PLATFORM", "auto")
    mode = os.environ.get("INVITE_MODE", "preview")
    selection = os.environ.get("INVITE_SELECTION", "all")
    campaign = os.environ.get("INVITE_CAMPAIGN", "")
    if campaign and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", campaign):
        raise InviteError("invalid_campaign")
    if (environment not in {"pro", "staging"} or platform not in {"auto", "ios", "android"}
            or mode not in {"preview", "send"} or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", selection)):
        raise InviteError("invalid_dispatch_inputs")
    if mode == "send" and os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise InviteError("send_requires_main")
    versions = {name: os.environ.get(f"INVITE_{name.upper()}_VERSION") or None for name in ("android", "ios")}
    with _session(_CLOUD_SCOPE) as cloud:
        roster = json.loads(_secret(cloud, "INVITE_ROSTER_SECRET"))
        key = _secret(cloud, "INVITE_HMAC_SECRET")
        if len(key) < 32:
            raise InviteError("invalid_approval_key")
        plan = make_plan(roster, environment=environment, platform=platform, selection=selection,
                         versions=versions, resolve=partial(_resolve, cloud=cloud))
        sender = os.environ.get("INVITE_SENDER", "").strip()
        approval = approval_code(key, environment, plan, campaign=campaign, sender=sender,
                                 revision=os.environ.get("GITHUB_SHA", ""))
        print(json.dumps({"environment": environment, "mode": mode, "custom_campaign": bool(campaign), **summary(plan)}, sort_keys=True))
        if mode == "preview":
            print(f"Preview approval code: {approval}")
            return 0
        if not hmac.compare_digest(approval, os.environ.get("INVITE_APPROVAL", "")):
            raise InviteError("send_requires_matching_preview")
        if not sender:
            raise InviteError("missing_approved_sender")
        resend_key = _secret(cloud, "INVITE_RESEND_SECRET").decode().strip()
        if not resend_key:
            raise InviteError("missing_resend_key")
        from google.cloud import storage

        ledger = GCSLedger(storage.Client().bucket(os.environ["INVITE_LEDGER_BUCKET"]), environment)

    def send(to, subject, html, *, idempotency_key):
        return mail.send(to, subject, html, sender=sender, idempotency_key=idempotency_key, api_key=resend_key)

    counts = deliver(environment, plan, key=key, sender=sender, send=send, ledger=ledger, campaign=campaign)
    print(json.dumps(counts, sort_keys=True))
    return 1 if counts["pending"] else 0


def main():
    # Cloud SDK or third-party logging must not surface request headers/bodies.
    logging.disable(logging.INFO)
    try:
        return run()
    except InviteError as error:
        print(f"Tester invitations stopped: {error}")
    except Exception:
        print("Tester invitations stopped: configuration, store verification or provider failure.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
