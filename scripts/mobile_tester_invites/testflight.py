"""Resolve a private TestFlight reminder through read-only App Store Connect data."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from .diagnostics import InviteError

_API = "https://api.appstoreconnect.apple.com"
_TESTFLIGHT_HELP = "https://testflight.apple.com/"
_ELIGIBLE_TESTER_STATES = {"INVITED", "ACCEPTED", "INSTALLED"}
_MARKETING_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,2}")
_BUILD_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+){0,2}")
_APP_ID = re.compile(r"[0-9]+")
_RESOURCE_ID = re.compile(r"[a-zA-Z0-9-]+")


class TestFlightResolutionError(InviteError):
    """Only fixed reason codes cross the adapter boundary."""


@dataclass(frozen=True)
class TestFlightTarget:
    """IDs supplied by the calling release workflow from its governed config."""

    app_id: str
    bundle_id: str
    group_id: str
    external: bool = False


# Reuse the exact fields selections when validating the local signer's scope.
APP_FIELDS = ("fields[apps]", "bundleId")
GROUP_FIELDS = ("fields[betaGroups]", "isInternalGroup,publicLinkEnabled")
TESTER_FIELDS = ("fields[betaTesters]", "email,inviteType,state")
BUILD_FIELDS = ("fields[builds]", "version,expired,processingState,buildAudienceType")
RELEASE_FIELDS = ("fields[preReleaseVersions]", "version,platform")
DETAIL_FIELDS = ("fields[buildBetaDetails]", "internalBuildState")


TESTFLIGHT_STORE = "https://apps.apple.com/app/id899247664"


def detail_fields(external):
    return (DETAIL_FIELDS[0], "externalBuildState") if external else DETAIL_FIELDS


def _fields(path: str, fields: tuple[str, str]) -> str:
    return f"{path}?{fields[0]}={fields[1]}"


def _get(client: httpx.Client, resource: str) -> dict:
    try:
        response = client.get(_API + resource, timeout=10.0, follow_redirects=False)
    except httpx.RequestError:
        raise TestFlightResolutionError("testflight_unavailable") from None
    if response.status_code in {401, 403}:
        raise TestFlightResolutionError("testflight_permission_denied", http_status=response.status_code)
    if response.status_code != 200:
        raise TestFlightResolutionError("testflight_unavailable", http_status=response.status_code)
    try:
        result = response.json()
    except ValueError:
        raise TestFlightResolutionError("testflight_invalid_response") from None
    if not isinstance(result, dict):
        raise TestFlightResolutionError("testflight_invalid_response")
    return result


def _attributes(resource, resource_type: str) -> dict:
    if (
        not isinstance(resource, dict)
        or resource.get("type") != resource_type
        or not isinstance(resource.get("attributes"), dict)
    ):
        raise TestFlightResolutionError("testflight_invalid_response")
    return resource["attributes"]


def _list(client: httpx.Client, resource: str, resource_type: str):
    original_path = urlsplit(resource).path
    visited = set()
    while resource not in visited and len(visited) < 20:
        visited.add(resource)
        result = _get(client, resource)
        if not isinstance(result.get("data"), list):
            raise TestFlightResolutionError("testflight_invalid_response")
        for entry in result["data"]:
            yield entry, _attributes(entry, resource_type)
        links = result.get("links", {})
        if not isinstance(links, dict):
            raise TestFlightResolutionError("testflight_invalid_response")
        next_page = links.get("next")
        if next_page is None:
            return
        if not isinstance(next_page, str):
            raise TestFlightResolutionError("testflight_invalid_response")
        try:
            next_url = urlsplit(next_page)
        except ValueError:
            raise TestFlightResolutionError("testflight_invalid_response") from None
        if (
            next_url.scheme != "https"
            or next_url.netloc != "api.appstoreconnect.apple.com"
            or next_url.path != original_path
            or not next_url.query
            or next_url.fragment
        ):
            raise TestFlightResolutionError("testflight_invalid_response")
        resource = f"{original_path}?{next_url.query}"
    raise TestFlightResolutionError("testflight_invalid_response")


def _check_recipients(client: httpx.Client, group: str, recipients: Sequence[str], external: bool) -> None:
    if (
        not recipients
        or isinstance(recipients, str)
        or any(not isinstance(email, str) or not email.strip() for email in recipients)
    ):
        raise TestFlightResolutionError("testflight_recipients_required")
    expected = {email.strip().casefold() for email in recipients}
    matched = set()
    for _, tester in _list(client, _fields(f"{group}/betaTesters", TESTER_FIELDS), "betaTesters"):
        email = tester.get("email")
        if not isinstance(email, str) or email.strip().casefold() not in expected:
            continue
        key = email.strip().casefold()
        if (
            key in matched
            or tester.get("inviteType") != "EMAIL"
            or (external and tester.get("state") == "INVITED")
            or tester.get("state") not in _ELIGIBLE_TESTER_STATES
        ):
            raise TestFlightResolutionError("testflight_tester_not_eligible")
        matched.add(key)
    if matched != expected:
        raise TestFlightResolutionError("testflight_tester_not_eligible")


def _build_versions(client: httpx.Client, group: str, requested: str | None, external: bool):
    resource = _fields(f"{group}/builds", BUILD_FIELDS)
    for entry, build in _list(client, resource, "builds"):
        number = build.get("version")
        if (
            build.get("processingState") != "VALID"
            or build.get("expired") is not False
            or (external and build.get("buildAudienceType") != "APP_STORE_ELIGIBLE")
            or build.get("buildAudienceType") not in {"INTERNAL_ONLY", "APP_STORE_ELIGIBLE"}
            or not isinstance(number, str)
            or not _BUILD_NUMBER.fullmatch(number)
            or (requested is not None and not requested.endswith(f" ({number})"))
        ):
            continue
        build_id = entry.get("id")
        if not isinstance(build_id, str) or not _RESOURCE_ID.fullmatch(build_id):
            raise TestFlightResolutionError("testflight_invalid_response")
        path = f"/v1/builds/{build_id}"
        release = _get(client, _fields(f"{path}/preReleaseVersion", RELEASE_FIELDS))
        release_attributes = _attributes(release.get("data"), "preReleaseVersions")
        marketing = release_attributes.get("version")
        if release_attributes.get("platform") != "IOS":
            continue
        if not isinstance(marketing, str) or not _MARKETING_VERSION.fullmatch(marketing):
            raise TestFlightResolutionError("testflight_invalid_response")
        version = f"{marketing} ({number})"
        if requested is not None and requested != version:
            continue
        fields = detail_fields(external)
        details = _get(client, _fields(f"{path}/buildBetaDetail", fields))
        if _attributes(details.get("data"), "buildBetaDetails").get(fields[1]) == "IN_BETA_TESTING":
            yield version


def resolve(
    environment: str,
    version: str | None,
    *,
    targets: Mapping[str, TestFlightTarget],
    recipients: Sequence[str],
    client: httpx.Client,
) -> tuple[str, str]:
    """Return the build label and the appropriate TestFlight destination.

    Supply a dedicated authenticated client for App Store Connect, and the private
    roster the calling workflow intends to contact. The URL is suitable for a
    reminder; acceptance always uses the recipient's separate Apple invitation.
    """
    target = targets.get(environment)
    if (
        environment not in {"pro", "staging"}
        or target is None
        or not _APP_ID.fullmatch(target.app_id)
        or not _RESOURCE_ID.fullmatch(target.group_id)
        or not target.bundle_id
    ):
        raise TestFlightResolutionError("testflight_target_missing")
    if version is not None and not re.fullmatch(
        rf"{_MARKETING_VERSION.pattern} \({_BUILD_NUMBER.pattern}\)", version,
    ):
        raise TestFlightResolutionError("testflight_invalid_version")

    app = f"/v1/apps/{target.app_id}"
    app_attributes = _attributes(_get(client, _fields(app, APP_FIELDS)).get("data"), "apps")
    if app_attributes.get("bundleId") != target.bundle_id:
        raise TestFlightResolutionError("testflight_app_mismatch")

    groups = _list(client, _fields(f"{app}/betaGroups", GROUP_FIELDS), "betaGroups")
    matches = [group for entry, group in groups if entry.get("id") == target.group_id]
    if (
        len(matches) != 1
        or matches[0].get("isInternalGroup") is not (not target.external)
        or (target.external and matches[0].get("publicLinkEnabled") is not False)
        or matches[0].get("publicLinkEnabled") is True
    ):
        raise TestFlightResolutionError("testflight_private_group_missing")

    group = f"/v1/betaGroups/{target.group_id}"
    versions = list(_build_versions(client, group, version, target.external))
    if not versions:
        raise TestFlightResolutionError("testflight_build_unavailable")
    def version_order(label: str) -> tuple:
        marketing, build = label[:-1].split(" (")
        return tuple(map(int, marketing.split("."))), tuple(map(int, build.split("."))), label

    _check_recipients(client, group, recipients, target.external)
    return max(versions, key=version_order), TESTFLIGHT_STORE if target.external else _TESTFLIGHT_HELP
