"""Combine private, observed store rosters into a single scoped manifest."""

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from .plan import _select


def import_roster(environment, verified_at, channels, exports):
    recipients = {}
    for platform, rows in exports.items():
        seen = set()
        for row in rows:
            address = row["email"].strip().lower()
            if address in seen:
                raise ValueError("duplicate export account")
            seen.add(address)
            locale = row.get("locale", "").strip()
            record = recipients.setdefault(address, {"email": address, "locale": "", "platforms": [], "sets": []})
            if locale and record["locale"] and locale != record["locale"]:
                raise ValueError("conflicting locale")
            if locale:
                record["locale"] = locale
            record["platforms"].append(platform)
            record["sets"] = sorted(set(record["sets"]) | set(row.get("sets", "").split()))
    for recipient in recipients.values():
        recipient["locale"] = recipient["locale"] or "es-ES"
    roster = {"schema": 1, "environment": environment, "verified_at": verified_at,
              "channels": channels, "recipients": list(recipients.values())}
    _select(roster, environment, "all", datetime.now(timezone.utc))
    return roster


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", required=True, choices=["pro", "staging"])
    parser.add_argument("--verified-at", required=True, help="Timestamp of Console observations (RFC 3339)")
    parser.add_argument("--android", type=Path, help="Private CSV from the assigned Play list")
    parser.add_argument("--ios", type=Path, help="Private CSV from the assigned TestFlight group")
    parser.add_argument("--channels", required=True, type=Path, help="Private JSON channel observations")
    parser.add_argument("--out", required=True, type=Path, help="New manifest path outside checkouts")
    args = parser.parse_args()
    try:
        # Keep personal data outside Git even when a caller chooses the wrong path.
        output = args.out.absolute()
        if output.parent.resolve() != output.parent or any((parent / ".git").exists() for parent in output.parents):
            raise ValueError("manifest path is not a private non-repository path")
        for parent in output.parents:
            if (parent / "AGENTS.md").exists() and (parent / "handoff").is_dir():
                raise ValueError("manifest path is inside the shared workspace")
        exports = {}
        for platform in ("android", "ios"):
            path = getattr(args, platform)
            if path:
                with path.open(encoding="utf-8-sig", newline="") as handle:
                    reader = csv.DictReader(handle)
                    if "email" not in (reader.fieldnames or []):
                        raise ValueError("missing email column")
                    exports[platform] = list(reader)
        channels = json.loads(args.channels.read_text())
        roster = import_roster(args.environment, args.verified_at, channels, exports)
        payload = json.dumps(roster, ensure_ascii=False, indent=2) + "\n"
        import os
        fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        print(f"Manifest prepared: {len(roster['recipients'])} unique accounts.")
        return 0
    except Exception:
        print("Manifest import failed. Check private paths, exports, locales and verification time.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
