"""Read-only Google Play release resolution for the two internal tracks."""

import re
from collections.abc import Callable

from requests.exceptions import HTTPError

from .diagnostics import InviteError

PLAY_TARGETS = {
    "pro": ("com.chispahoop.app", "https://play.google.com/apps/internaltest/4701420747099594297"),
    "staging": ("com.chispahoop.app.staging", "https://play.google.com/apps/internaltest/4701327311819796128"),
}
_PUBLISHED = "RELEASE_LIFECYCLE_STATE_PUBLISHED"


def _read_releases(package: str, get_json: Callable[[str], dict]) -> list[dict]:
    tracks = f"applications/{package}/tracks"
    base = f"https://androidpublisher.googleapis.com/androidpublisher/v3/{tracks}"
    track = "qa"
    try:
        document = get_json(f"{base}/{track}/releases")
    except HTTPError as error:
        if error.response is None or error.response.status_code != 404:
            raise
        track = "internal"
        try:
            document = get_json(f"{base}/{track}/releases")
        except HTTPError as fallback_error:
            if fallback_error.response is not None and fallback_error.response.status_code == 404:
                raise InviteError("play_internal_track_not_found", http_status=404) from None
            raise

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
    get_json: Callable[[str], dict],
) -> tuple[str, str]:
    """Cross-check a recent Console installability observation against Play.

    The release API includes halted rollouts in PUBLISHED. The private roster
    attests the version shown as available in Console. One track opt-in link
    cannot pin a build, so only the latest corroborated code may be advertised.
    """
    package, link = PLAY_TARGETS[environment]
    active = set()
    for release in _read_releases(package, get_json):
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
