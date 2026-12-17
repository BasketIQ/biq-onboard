"""Generate one fifteen-minute Apple GET token per resolver request on the signing Mac."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time

import httpx

from . import asc_auth, plan, testflight


class _RecordingAuth(httpx.Auth):
    requires_response_body = True

    def __init__(self, *, sign, target, issued_at, now):
        self.sign = sign
        self.target = target
        self.issued_at = issued_at
        self.now = now
        self.expires_at = issued_at + asc_auth.LIFETIME_SECONDS
        self.build_ids: set[str] = set()
        self.requests: dict[str, str] = {}

    def auth_flow(self, request):
        if self.now() >= self.expires_at:
            raise testflight.TestFlightResolutionError("testflight_token_bundle_expired")
        resource = asc_auth.apple_resource(request)
        if not asc_auth.allowed_resource(resource, self.target, self.build_ids):
            raise testflight.TestFlightResolutionError("testflight_token_destination_denied")
        if resource not in self.requests:
            if len(self.requests) >= asc_auth.MAX_REQUESTS:
                raise testflight.TestFlightResolutionError("testflight_token_bundle_too_large")
            self.requests[resource] = self.sign("GET " + resource, self.issued_at, self.expires_at)
        request.headers["Authorization"] = "Bearer " + self.requests[resource]
        response = yield request
        if response.status_code == 200 and request.url.path == f"/v1/betaGroups/{self.target.group_id}/builds":
            data = response.json().get("data")
            if not isinstance(data, list):
                raise testflight.TestFlightResolutionError("testflight_invalid_response")
            for entry in data:
                identifier = entry.get("id") if isinstance(entry, dict) else None
                if isinstance(identifier, str) and re.fullmatch(r"[a-zA-Z0-9-]+", identifier):
                    self.build_ids.add(identifier)
            if len(self.build_ids) > asc_auth.MAX_REQUESTS:
                raise testflight.TestFlightResolutionError("testflight_token_bundle_too_large")


def build_token_package(*, environment, target, recipients, version, sign, now=time.time, transport=None):
    """Run the real resolver with scoped tokens and retain only the used requests."""
    identity = asc_auth.target_identity(environment, target)
    auth = _RecordingAuth(sign=sign, target=target, issued_at=int(now()), now=now)
    with httpx.Client(auth=auth, follow_redirects=False, trust_env=False, transport=transport) as client:
        resolved, _ = testflight.resolve(
            environment, version, targets={environment: target}, recipients=recipients, client=client,
        )
    bundle = {
        "schema": 1, "environment": environment, "target": identity,
        "issued_at": auth.issued_at, "expires_at": auth.expires_at,
        "build_ids": sorted(auth.build_ids), "requests": auth.requests,
    }
    asc_auth.ScopedASCAuth(bundle, environment=environment, target=target, now=now)
    return bundle, resolved


# SHA-256 of the retired ASC key ID published in biq-app-cfg. This is
# the identifier fingerprint, not a fingerprint or copy of the signing key.
_RETIRED_KEY_ID = "2486de07e196a80602766aa744a59130b3bc06bf5be772629edbd60465b04b7d"


def _custody_file(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    metadata = resolved.stat()
    if (path.is_symlink()
            or any(os.path.lexists(parent / ".git") for candidate in (path.absolute(), resolved)
                   for parent in candidate.parents)
            or not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or metadata.st_mode & 0o077):
        raise ValueError("invalid_local_asc_key_custody")
    return resolved


def _local_signer(config_path: Path):
    cfg = _custody_file(config_path)
    directory = cfg.parent.stat()
    if directory.st_uid != os.getuid() or directory.st_mode & 0o077:
        raise ValueError("invalid_local_asc_key_custody")
    config = json.loads(cfg.read_text())
    name = config["private_key_file"]
    key_id = config["key_id"]
    if (not re.fullmatch(r"[a-zA-Z0-9_-]+\.p8", name)
            or not re.fullmatch(r"[A-Z0-9]{10}", key_id)
            or hashlib.sha256(key_id.encode("ascii")).hexdigest() == _RETIRED_KEY_ID):
        raise ValueError("invalid_local_asc_key_custody")
    private_key = _custody_file(cfg.parent / name).read_bytes()

    import jwt

    def sign(scope, issued_at, expires_at):
        return jwt.encode(
            {"iss": config["issuer_id"], "iat": issued_at, "exp": expires_at,
             "aud": "appstoreconnect-v1", "scope": [scope]},
            private_key, algorithm="ES256", headers={"kid": key_id},
        )

    return sign


def _secret_command(environment, project):
    command = [
        "gcloud", "secrets", "versions", "add",
        f"BIQ_ONBOARD_INVITES_{environment.upper()}_ASC",
        f"--project={project}", "--data-file=-", "--quiet", "--format=value(name)",
    ]
    return command


def _add_secret_version(*, bundle, environment, project):
    if bundle["environment"] != environment:
        raise ValueError("wrong_asc_secret_environment")
    payload = json.dumps(bundle, separators=(",", ":"), ensure_ascii=True).encode()
    if len(payload) > asc_auth.MAX_PACKAGE_BYTES:
        raise ValueError("testflight_token_bundle_too_large")
    result = subprocess.run(
        _secret_command(environment, project),
        input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        check=True, timeout=30,
    )
    version = result.stdout.strip().rsplit(b"/", 1)[-1]
    if not re.fullmatch(rb"[1-9][0-9]*", version):
        raise ValueError("published_asc_secret_version_unconfirmed")
    return int(version)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", choices=tuple(asc_auth.BUNDLES), required=True)
    parser.add_argument("--roster", type=Path, required=True, help="Private verified roster for this environment")
    parser.add_argument("--asc-config", type=Path, required=True,
                        help="Private Apple signing configuration outside Git")
    parser.add_argument("--selection", default="all")
    parser.add_argument("--version", help="Exact optional label, e.g. '0.1.5 (9)'")
    parser.add_argument("--publish", action="store_true", help="Add one version to the existing environment-specific secret")
    parser.add_argument("--project", help="Secret Manager project for --publish")
    args = parser.parse_args(argv)
    if args.publish != bool(args.project):
        parser.error("--publish requires --project")

    try:
        roster = json.loads(args.roster.read_text())
        channels, rows = plan._select(roster, args.environment, args.selection, datetime.now(timezone.utc))
        channel = channels["ios"]
        target = testflight.TestFlightTarget(
            channel["app_id"], asc_auth.BUNDLES[args.environment], channel["group_id"], external=channel.get("external") is True,
        )
        recipients = [row["email"] for row in rows if "ios" in row["platforms"]]
        if not recipients:
            raise ValueError("no_ios_recipients")
        bundle, resolved = build_token_package(
            environment=args.environment, target=target, recipients=recipients,
            version=args.version, sign=_local_signer(args.asc_config),
        )
        if args.publish:
            secret_version = _add_secret_version(
                bundle=bundle, environment=args.environment, project=args.project,
            )
            print(f"ASC token bundle written to Secret Manager version {secret_version}.")
        print(f"TestFlight {args.environment}: {resolved}; {len(bundle['requests'])} scoped GETs; "
              f"expires at Unix time {bundle['expires_at']}.")
        return 0
    except testflight.TestFlightResolutionError as error:
        print(f"Apple token preparation failed ({error.reason}).")
    except (OSError, ValueError, KeyError, TypeError, ImportError, subprocess.SubprocessError):
        print("Apple token preparation failed. Check local configuration and, for publish, Secret Manager access.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
