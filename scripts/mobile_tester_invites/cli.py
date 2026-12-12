"""GitHub Actions entry point. Never print provider responses or recipient data."""

import base64
import hmac
import json
import logging
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import partial

from . import mail
from .diagnostics import InviteError, PhaseFailure, failure_for, report_phase
from .plan import approval_code, deliver, make_plan, summary
from .play import resolve_play

_CLOUD_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
_PLAY_SCOPE = "https://www.googleapis.com/auth/androidpublisher"
_RETRY_WINDOW = timedelta(hours=22)
_SECRET_PHASES = {
    "INVITE_ROSTER_SECRET": "secret_manager.roster",
    "INVITE_HMAC_SECRET": "secret_manager.approval",
    "INVITE_ASC_SECRET": "secret_manager.asc",
    "INVITE_RESEND_SECRET": "secret_manager.provider",
}


class GCSLedger:
    """Immutable reservation and sent markers. Keys are HMACs, never addresses."""

    def __init__(self, bucket, environment):
        self.bucket = bucket
        self.prefix = f"tester-invites/v1/{environment}/"

    @report_phase("ledger.reserve")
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

    @report_phase("ledger.complete")
    def complete(self, identity: str) -> None:
        from google.api_core.exceptions import PreconditionFailed

        marker = self.bucket.blob(self.prefix + identity + ".sent")
        try:
            marker.upload_from_string("sent", if_generation_match=0, timeout=10)
        except PreconditionFailed:
            pass


@report_phase("wif")
def _session(scope: str):
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=[scope])
    return AuthorizedSession(credentials)


def _google_json(session, url: str) -> dict:
    response = session.get(url, timeout=10, allow_redirects=False)
    if 300 <= response.status_code < 400:
        raise InviteError("unexpected_http_redirect", http_status=response.status_code)
    response.raise_for_status()
    return response.json()


def _secret(session, variable: str) -> bytes:
    with report_phase(_SECRET_PHASES[variable]):
        name = os.environ.get(variable, "")
        resource = re.fullmatch(
            r"projects/[a-z0-9-]+(?:/locations/(?P<region>[a-z][a-z0-9-]*))?"
            r"/secrets/[A-Z0-9_]+/versions/[1-9][0-9]*",
            name,
        )
        if resource is None:
            raise InviteError("missing_or_unpinned_secret_reference")
        region = resource.group("region")
        endpoint = f"secretmanager.{region}.rep.googleapis.com" if region else "secretmanager.googleapis.com"
        document = _google_json(session, f"https://{endpoint}/v1/{name}:access")
        return base64.b64decode(document["payload"]["data"], validate=True)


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

        secret = _secret(cloud, "INVITE_ASC_SECRET")
        with report_phase("asc"):
            expected_bundle = "com.chispahoop.app" + (".staging" if environment == "staging" else "")
            targets = {environment: ios.TestFlightTarget(
                app_id=channel["app_id"], bundle_id=expected_bundle, group_id=channel["group_id"],
            )}
            with _asc_client(json.loads(secret)) as client:
                return ios.resolve(environment, version, targets=targets, recipients=recipients, client=client)
    with report_phase("play"), _session(_PLAY_SCOPE) as session:
        return resolve_play(environment, version, verified_version=channel["version"],
                            verified_name=channel.get("name"), get_json=partial(_google_json, session))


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
        secret = _secret(cloud, "INVITE_ROSTER_SECRET")
        with report_phase("roster"):
            roster = json.loads(secret)
        key = _secret(cloud, "INVITE_HMAC_SECRET")
        if len(key) < 32:
            raise PhaseFailure("secret_manager.approval", "invalid_approval_key")
        with report_phase("plan"):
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
        resend_key = _secret(cloud, "INVITE_RESEND_SECRET")
        with report_phase("secret_manager.provider"):
            resend_key = resend_key.decode().strip()
            if not resend_key:
                raise InviteError("missing_resend_key")
        with report_phase("ledger.setup"):
            from google.cloud import storage

            ledger = GCSLedger(storage.Client().bucket(os.environ["INVITE_LEDGER_BUCKET"]), environment)

    provider_failures = Counter()

    def send(to, subject, html, *, idempotency_key):
        result = mail.send(to, subject, html, sender=sender, idempotency_key=idempotency_key, api_key=resend_key)
        failure = result.get("failure")
        if isinstance(failure, PhaseFailure):
            provider_failures[json.dumps(failure.fields(), sort_keys=True)] += 1
        return result

    try:
        counts = deliver(environment, plan, key=key, sender=sender, send=send, ledger=ledger, campaign=campaign)
    finally:
        if provider_failures:
            print(json.dumps({"provider_failures": [
                {**json.loads(diagnostic), "count": count} for diagnostic, count in sorted(provider_failures.items())
            ]}, sort_keys=True))
    print(json.dumps(counts, sort_keys=True))
    return 1 if counts["pending"] else 0


def main():
    # Cloud SDK or third-party logging must not surface request headers/bodies.
    previous_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        return run()
    except Exception as error:
        diagnostic = failure_for("configuration", error)
        print(json.dumps({"tester_invitations_stopped": diagnostic.fields()}, sort_keys=True))
        return 1
    finally:
        logging.disable(previous_level)


if __name__ == "__main__":
    raise SystemExit(main())
