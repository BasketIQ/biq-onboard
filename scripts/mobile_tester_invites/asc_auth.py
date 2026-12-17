"""Consume an environment-bound package of exact, short-lived Apple GET tokens."""

from __future__ import annotations

import base64
import binascii
import json
import re
import time
from urllib.parse import parse_qsl, urlsplit

import httpx

from . import testflight

APPLE_HOST = "api.appstoreconnect.apple.com"
LIFETIME_SECONDS = 15 * 60
MAX_REQUESTS = 80
MAX_PACKAGE_BYTES = 64 * 1024
BUNDLES = {"pro": "com.chispahoop.app", "staging": "com.chispahoop.app.staging"}
_PIECE = re.compile(r"[A-Za-z0-9_-]+")
_ID = re.compile(r"[A-Za-z0-9-]+")
_SAFE_RESOURCE = re.compile(r"[/A-Za-z0-9._?=&,%:+~\[\]-]+")


def _error(code="testflight_invalid_token_bundle"):
    return testflight.TestFlightResolutionError(code)


def target_identity(environment, target):
    if (
        environment not in BUNDLES
        or target.bundle_id != BUNDLES[environment]
        or not re.fullmatch(r"[0-9]+", target.app_id)
        or not _ID.fullmatch(target.group_id)
    ):
        raise _error()
    return {"app_id": target.app_id, "bundle_id": target.bundle_id, "group_id": target.group_id}


def apple_resource(request: httpx.Request) -> str:
    url = request.url
    if (
        request.method != "GET"
        or url.scheme != "https"
        or url.host != APPLE_HOST
        or url.port is not None
        or url.userinfo
        or url.fragment
    ):
        raise _error("testflight_token_destination_denied")
    # Apple's scope syntax uses literal brackets in the fields selectors.
    raw = url.raw_path.decode("ascii")
    resource = re.sub(r"%5[bB]", "[", raw)
    resource = re.sub(r"%5[dD]", "]", resource)
    if not _SAFE_RESOURCE.fullmatch(resource):
        raise _error("testflight_token_destination_denied")
    return resource


def allowed_resource(resource: str, target, builds: set[str]) -> bool:
    url = urlsplit(resource)
    if url.scheme or url.netloc or url.fragment:
        return False
    app = f"/v1/apps/{target.app_id}"
    group = f"/v1/betaGroups/{target.group_id}"
    rules = {
        app: (testflight.APP_FIELDS, False),
        f"{app}/betaGroups": (testflight.GROUP_FIELDS, True),
        f"{group}/betaTesters": (testflight.TESTER_FIELDS, True),
        f"{group}/builds": (testflight.BUILD_FIELDS, True),
    }
    for build in builds:
        rules[f"/v1/builds/{build}/preReleaseVersion"] = (testflight.RELEASE_FIELDS, False)
        rules[f"/v1/builds/{build}/buildBetaDetail"] = (testflight.detail_fields(target.external), False)
    rule = rules.get(url.path)
    if rule is None:
        return False
    try:
        pairs = parse_qsl(url.query, strict_parsing=True)
    except ValueError:
        return False
    parameters = dict(pairs)
    fields, paginated = rule
    if len(parameters) != len(pairs) or parameters.pop(fields[0], None) != fields[1]:
        return False
    return not parameters or (paginated and parameters.keys() <= {"cursor", "limit"})


def _claims(token):
    def decode(piece):
        if not _PIECE.fullmatch(piece):
            raise ValueError
        return base64.urlsafe_b64decode(piece + "=" * (-len(piece) % 4))

    if not isinstance(token, str) or len(token) > 4096:
        raise _error()
    try:
        header, payload, signature = token.split(".")
        header, payload = json.loads(decode(header)), json.loads(decode(payload))
        if (
            len(decode(signature)) != 64
            or not isinstance(header, dict)
            or header.get("alg") != "ES256"
            or header.get("typ") != "JWT"
            or not isinstance(header.get("kid"), str)
            or not header["kid"]
            or not isinstance(payload, dict)
        ):
            raise ValueError
    except (ValueError, TypeError, binascii.Error):
        raise _error() from None
    return payload


class ScopedASCAuth(httpx.Auth):
    """Attach a signed token only to the scoped request. Apple verifies its signature."""

    def __init__(self, bundle, *, environment, target, now=time.time):
        identity = target_identity(environment, target)
        if (
            not isinstance(bundle, dict)
            or bundle.keys() != {"schema", "environment", "target", "issued_at", "expires_at", "build_ids", "requests"}
            or bundle["schema"] != 1
            or bundle["environment"] != environment
            or bundle["target"] != identity
        ):
            raise _error()
        self._now = now
        issued_at, self._expires_at = bundle["issued_at"], bundle["expires_at"]
        if (
            type(issued_at) is not int
            or type(self._expires_at) is not int
            or self._expires_at - issued_at != LIFETIME_SECONDS
            or issued_at > now() + 30
        ):
            raise _error()
        self._check_expiry()

        builds, requests = bundle["build_ids"], bundle["requests"]
        if (
            not isinstance(builds, list)
            or len(builds) > MAX_REQUESTS
            or any(not isinstance(build, str) or not _ID.fullmatch(build) for build in builds)
            or not isinstance(requests, dict)
            or not (1 <= len(requests) <= MAX_REQUESTS)
        ):
            raise _error()
        self._tokens = {}
        for resource, token in requests.items():
            if (
                not isinstance(resource, str)
                or not _SAFE_RESOURCE.fullmatch(resource)
                or not allowed_resource(resource, target, set(builds))
            ):
                raise _error()
            claims = _claims(token)
            if (
                claims.get("scope") != ["GET " + resource]
                or type(claims.get("iat")) is not int
                or claims["iat"] != issued_at
                or type(claims.get("exp")) is not int
                or claims["exp"] != self._expires_at
                or claims.get("aud") != "appstoreconnect-v1"
                or not isinstance(claims.get("iss"), str)
                or not claims["iss"]
            ):
                raise _error()
            self._tokens[resource] = token

    def _check_expiry(self):
        if self._now() >= self._expires_at:
            raise _error("testflight_token_bundle_expired")

    def auth_flow(self, request):
        self._check_expiry()
        token = self._tokens.get(apple_resource(request))
        if token is None:
            raise _error("testflight_token_destination_denied")
        request.headers["Authorization"] = "Bearer " + token
        yield request


def scoped_asc_client(bundle, *, environment, target):
    auth = ScopedASCAuth(bundle, environment=environment, target=target)
    return httpx.Client(auth=auth, follow_redirects=False, trust_env=False)
