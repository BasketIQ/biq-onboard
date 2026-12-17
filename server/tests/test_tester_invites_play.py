"""Contract checks for the read-only Play release resolver."""

import json

import pytest
from requests import Response
from requests.exceptions import HTTPError

from mobile_tester_invites.diagnostics import InviteError
from mobile_tester_invites.play import PLAY_TARGETS, resolve_play


def _http_error(status):
    response = Response()
    response.status_code = status
    return HTTPError("private response", response=response)


def _release(track, code=7, name="0.1.5 (7) · PRO"):
    return {"track": track, "releaseLifecycleState": "RELEASE_LIFECYCLE_STATE_PUBLISHED",
            "activeArtifacts": [{"versionCode": code}], "releaseName": name}


@pytest.mark.parametrize("env", ["pro", "staging"])
@pytest.mark.parametrize("full_name", [False, True])
def test_qa_404_tries_internal_for_same_app(env, full_name):
    package, link = PLAY_TARGETS[env]
    path = f"applications/{package}/tracks"
    used = []

    def get(url):
        used.append(url)
        if url.endswith("/qa/releases"):
            raise _http_error(404)
        return {"releases": [_release(f"{path}/internal" if full_name else "internal")]}

    assert resolve_play(env, "7", verified_version="7", verified_name="0.1.5", get_json=get) == ("0.1.5 (7)", link)
    assert used == [f"https://androidpublisher.googleapis.com/androidpublisher/v3/{path}/{track}/releases"
                    for track in ("qa", "internal")]


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_other_http_errors_do_not_try_internal(status, monkeypatch):
    monkeypatch.setattr("mobile_tester_invites.play.time.sleep", lambda _: None)
    calls = []

    def get(url):
        calls.append(url)
        raise _http_error(status)

    with pytest.raises(InviteError) as error:
        resolve_play("pro", None, verified_version="7", get_json=get)
    assert error.value.http_status == status
    assert len(calls) == (3 if status in (429, 500) else 1)
    assert all(url.endswith("/qa/releases") for url in calls)


@pytest.mark.parametrize("track", [
    "internal", "production", "alpha", "wear:qa",
    "applications/com.chispahoop.app.staging/tracks/qa",
    "applications/com.chispahoop.app/tracks/internal",
    None,
])
def test_qa_rejects_mixed_response_without_retry(track):
    calls = []

    def get(url):
        calls.append(url)
        return {"releases": [_release("qa"), _release(track)]}

    with pytest.raises(InviteError, match="play_release_track_mismatch"):
        resolve_play("pro", None, verified_version="7", get_json=get)
    assert len(calls) == 1


def test_fallback_rejects_releases_from_another_track():
    def get(url):
        if url.endswith("/qa/releases"):
            raise _http_error(404)
        return {"releases": [_release("alpha")]}

    with pytest.raises(InviteError, match="play_release_track_mismatch"):
        resolve_play("pro", None, verified_version="7", get_json=get)


def test_qa_success_top_version_only_uses_active_artifacts_and_attested_name():
    calls = []

    def get(url):
        calls.append(url)
        track = "applications/com.chispahoop.app/tracks/qa"
        return {"releases": [_release(track, "8", "0.1.6 (8) · PRO"), _release(track, 7)]}

    assert resolve_play("pro", None, verified_version="8", verified_name="0.1.6", get_json=get)[0] == "0.1.6 (8)"
    with pytest.raises(InviteError, match="play_version_unavailable_or_unverified"):
        resolve_play("pro", "7", verified_version="8", get_json=get)
    assert all(url.endswith("/qa/releases") for url in calls)


def test_empty_qa_does_not_trigger_fallback():
    calls = []

    def get(url):
        calls.append(url)
        return {"releases": []}

    with pytest.raises(InviteError, match="play_no_verifiable_release"):
        resolve_play("staging", None, verified_version="7", get_json=get)
    assert len(calls) == 1
    assert all(url.endswith("/qa/releases") for url in calls)


@pytest.mark.parametrize("reason", ["rateLimitExceeded", "RATE_LIMIT_EXCEEDED"])
def test_play_throttle_recovers_on_same_track(monkeypatch, caplog, reason):
    delays = []
    monkeypatch.setattr("mobile_tester_invites.play.time.sleep", delays.append)
    error = _http_error(403)
    error.response.headers["Retry-After"] = "6"
    error.response._content = json.dumps({"error": {
        "details": [{"reason": reason}], "message": "secret-content"
    }}).encode()
    calls = []

    def get(url):
        calls.append(url)
        if len(calls) == 1:
            raise _http_error(404)
        if len(calls) == 2:
            raise error
        return {"releases": [_release("internal")]}

    assert resolve_play("pro", None, verified_version="7", get_json=get)[0] == "7"
    assert delays == [6] and calls[1] == calls[2]
    assert reason in caplog.text and "secret-content" not in caplog.text


def test_play_permission_failure_redacts_untrusted_data(caplog):
    error = _http_error(403)
    error.response._content = b'{"error":{"errors":[{"reason":"private-value"}],"status":"PERMISSION_DENIED"}}'

    def get(url):
        raise error

    with pytest.raises(InviteError, match="PERMISSION_DENIED"):
        resolve_play("pro", None, verified_version="7", get_json=get)
    assert "private" not in caplog.text
    assert "attempt=1" in caplog.text and "retry_seconds" not in caplog.text


def test_alpha_uses_closed_test_for_pro_only():
    def get(url):
        assert url.endswith("/com.chispahoop.app/tracks/alpha/releases")
        return {"releases": [_release("alpha")]}
    assert resolve_play("pro", "7", verified_version="7", verified_name="0.1.5", track="alpha",
                        get_json=get) == ("0.1.5 (7)", "https://play.google.com/apps/testing/com.chispahoop.app")
    for env, track in [("staging", "alpha"), ("pro", "unknown")]:
        with pytest.raises(InviteError):
            resolve_play(env, None, verified_version="7", track=track, get_json=get)


def test_alpha_never_falls_back_to_internal():
    def missing(url):
        assert url.endswith("/alpha/releases")
        raise _http_error(404)
    for get in [missing, lambda _: {"releases": [_release("internal")]}]:
        with pytest.raises(InviteError):
            resolve_play("pro", None, verified_version="7", track="alpha", get_json=get)
