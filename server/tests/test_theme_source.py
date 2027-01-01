"""Reject drift from the reviewed Theme package, including the editor."""
import hashlib
import json
from pathlib import Path


def test_pinned_theme_sources():
    base = Path(__file__).resolve().parents[2]
    lock = json.loads((base / "theme.lock.json").read_text())
    assert lock["repository"] == "BasketIQ/biq-theme"
    assert len(lock["commit"]) == 40
    server = "server/src/biq_onboard_server/"
    assert set(lock["files"]) == {
        "app/src/theme-editor.ts",
        server + "routers/theme.py",
        server + "theme_publication.py",
        server + "identity_smart.py",
        server + "identity_assets.py",
    }
    for path, digest in lock["files"].items():
        assert hashlib.sha256((base / path).read_bytes()).hexdigest() == digest, path
