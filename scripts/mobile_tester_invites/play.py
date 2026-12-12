"""Read-only Google Play release resolution for the two internal tracks."""

import re
from collections.abc import Callable

from .plan import InviteError

PLAY_TARGETS = {
    "pro": ("com.chispahoop.app", "https://play.google.com/apps/internaltest/4701420747099594297"),
    "staging": ("com.chispahoop.app.staging", "https://play.google.com/apps/internaltest/4701327311819796128"),
}
_PUBLISHED = "RELEASE_LIFECYCLE_STATE_PUBLISHED"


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
    url = f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{package}/tracks/qa/releases"
    active = {
        (str(artifact["versionCode"]), release.get("releaseName", ""))
        for release in get_json(url).get("releases", [])
        if release.get("track") == "qa" and release.get("releaseLifecycleState") == _PUBLISHED
        for artifact in release.get("activeArtifacts", [])
    }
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
