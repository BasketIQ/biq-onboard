"""Read-only Google Play release resolution for internal testing and PRO Alpha."""

import logging
import re
import time
from collections.abc import Callable

from requests.exceptions import ConnectionError, HTTPError, SSLError, Timeout

from .diagnostics import InviteError

PRO_ALPHA_URL = "https://play.google.com/apps/testing/com.chispahoop.app"
PLAY_TARGETS = {
    "pro": ("com.chispahoop.app", "https://play.google.com/apps/internaltest/4701420747099594297"),
    "staging": ("com.chispahoop.app.staging", "https://play.google.com/apps/internaltest/4701327311819796128"),
}
_PUBLISHED = "RELEASE_LIFECYCLE_STATE_PUBLISHED"


# Only these literal API codes may be logged. Never forward provider messages.
_RATE_LIMITS = {"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED"}
_SAFE_REASONS = _RATE_LIMITS | {
    "permissionDenied", "insufficientPermissions", "accessNotConfigured",
    "forbidden", "quotaExceeded", "dailyLimitExceeded", "backendError",
    "SERVICE_DISABLED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT", "IAM_PERMISSION_DENIED",
    "PERMISSION_DENIED", "RESOURCE_EXHAUSTED", "UNAUTHENTICATED", "UNAVAILABLE",
}
_LOG = logging.getLogger(__name__)


def _play_reason(response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return "http_error"
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        for key in ("details", "errors"):
            items = error.get(key)
            if isinstance(items, list):
                for item in items:
                    reason = item.get("reason") if isinstance(item, dict) else None
                    if isinstance(reason, str) and reason in _SAFE_REASONS:
                        return reason
        status = error.get("status")
        if isinstance(status, str) and status in _SAFE_REASONS:
            return status
    return "http_error"


def _fetch_track(base: str, track: str, get_json: Callable[[str], dict]) -> dict:
    for attempt in range(1, 4):
        delay = 2 ** attempt
        status = None
        try:
            return get_json(f"{base}/{track}/releases")
        except HTTPError as exc:
            response = exc.response
            if response is None or response.status_code == 404:
                raise
            status = response.status_code
            reason = _play_reason(response)
            retry = status in (408, 429, 500, 502, 503, 504) or (
                status == 403 and reason in _RATE_LIMITS
            )
            after = response.headers.get("Retry-After")
            if after is not None:
                if re.fullmatch(r"[0-9]{1,2}", after) and int(after) <= 30:
                    delay = max(delay, int(after))
                else:
                    retry = False
        except SSLError:
            raise
        except (ConnectionError, Timeout):
            reason = "transport_error"
            retry = True
        if not retry or attempt == 3:
            _LOG.warning("Play track=%s attempt=%d reason=%s status=%s stopped", track, attempt, reason, status)
            raise InviteError(reason, http_status=status) from None
        _LOG.warning("Play track=%s attempt=%d reason=%s status=%s retry_seconds=%d",
                     track, attempt, reason, status, delay)
        time.sleep(delay)


def _read_releases(package: str, get_json: Callable[[str], dict], *, alpha: bool) -> list[dict]:
    tracks = f"applications/{package}/tracks"
    base = f"https://androidpublisher.googleapis.com/androidpublisher/v3/{tracks}"
    for track in (("alpha",) if alpha else ("qa", "internal")):
        try:
            document = _fetch_track(base, track, get_json)
            break
        except HTTPError as error:
            if error.response is None or error.response.status_code != 404:
                raise
    else:
        raise InviteError("play_alpha_not_found" if alpha else "play_internal_track_not_found", http_status=404) from None

    releases = document.get("releases", []) if isinstance(document, dict) else None
    if not isinstance(releases, list) or any(not isinstance(release, dict) for release in releases):
        raise InviteError("play_invalid_release_response")
    if any(release.get("track") not in (track, f"{tracks}/{track}") for release in releases):
        raise InviteError("play_release_track_mismatch")
    return releases


def resolve_play(
    environment: str,
    version: str | None,
    *,
    verified_version: str,
    verified_name: str | None = None,
    track: str = "internal",
    get_json: Callable[[str], dict],
) -> tuple[str, str]:
    """Cross-check a recent Console installability observation against Play.

    The release API includes halted rollouts in PUBLISHED. The private roster
    attests the version shown as available in Console. One track opt-in link
    cannot pin a build, so only the latest corroborated code may be advertised.
    """
    package, link = PLAY_TARGETS[environment]
    if track == "alpha" and environment == "pro":
        link = PRO_ALPHA_URL
    elif track != "internal":
        raise InviteError("play_invalid_track")
    active = set()
    for release in _read_releases(package, get_json, alpha=track == "alpha"):
        if release.get("releaseLifecycleState") != _PUBLISHED:
            continue
        artifacts = release.get("activeArtifacts", [])
        name = release.get("releaseName", "")
        if not isinstance(artifacts, list) or not isinstance(name, str):
            raise InviteError("play_invalid_release_response")
        for artifact in artifacts:
            if not isinstance(artifact, dict) or "versionCode" not in artifact:
                raise InviteError("play_invalid_release_response")
            active.add((str(artifact["versionCode"]), name))
    codes = {code for code, _ in active}
    if not codes or any(not re.fullmatch(r"[1-9][0-9]{0,9}", code) for code in codes):
        raise InviteError("play_no_verifiable_release")
    latest = max(codes, key=int)
    if verified_version != latest or (version is not None and version != latest):
        raise InviteError("play_version_unavailable_or_unverified")
    if verified_name:
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", verified_name):
            raise InviteError("invalid_play_version_name")
        display = f"{verified_name} ({latest})"
        if not any(code == latest and (name == display or name.startswith(display + " · "))
                   for code, name in active):
            raise InviteError("play_version_name_not_corroborated")
        return display, link
    return latest, link
