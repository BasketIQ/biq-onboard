"""Contract checks for the read-only Play release resolver."""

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
def test_other_http_errors_do_not_try_internal(status):
    calls = []

    def get(url):
        calls.append(url)
        raise _http_error(status)

    with pytest.raises(HTTPError) as error:
        resolve_play("pro", None, verified_version="7", get_json=get)
    assert error.value.response.status_code == status
    assert len(calls) == 1 and calls[0].endswith("/qa/releases")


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
    assert len(calls) == 1 and calls[0].endswith("/qa/releases")
