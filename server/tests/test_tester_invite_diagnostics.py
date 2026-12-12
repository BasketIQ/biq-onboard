"""Operational diagnostics must never report untrusted exception contents."""

import json
from types import SimpleNamespace

import httpx
import pytest
import requests
from google.api_core.exceptions import Forbidden
from google.auth.exceptions import RefreshError

from mobile_tester_invites import cli, mail

_PRIVATE = "user@fixture.test https://private.test/resource sensitive-payload bearer-fixture"


def _assert_cli(monkeypatch, capsys, operation, *, phase, reason, status=None):
    monkeypatch.setattr(cli, "run", operation)
    assert cli.main() == 1
    output = capsys.readouterr().out
    fields = {"phase": phase, "reason": reason}
    if status is not None:
        fields["http_status"] = status
    assert json.loads(output) == {"tester_invitations_stopped": fields}
    for secret in _PRIVATE.split():
        assert secret not in output


def _requests_failure(status):
    response = requests.Response()
    response.status_code = status
    response.url = "https://private.test/resource"
    response.reason = _PRIVATE
    response._content = _PRIVATE.encode()
    return response


@pytest.mark.parametrize("role,status", [("ROSTER", 403), ("HMAC", 404)])
def test_secret_manager_emits_role_and_status_without_secret_path(monkeypatch, capsys, role, status):
    name = f"INVITE_{role}_SECRET"
    monkeypatch.setenv(name, "projects/sensitive-payload/secrets/PRIVATE_RESOURCE/versions/2")
    session = SimpleNamespace(get=lambda *args, **kwargs: _requests_failure(status))
    _assert_cli(monkeypatch, capsys, lambda: cli._secret(session, name),
                phase="secret_manager.roster" if role == "ROSTER" else "secret_manager.approval",
                reason="http_error", status=status)


def test_lazy_credential_refresh_errors_are_attributed_to_wif(monkeypatch, capsys):
    monkeypatch.setenv("INVITE_ROSTER_SECRET", "projects/sensitive-payload/secrets/PRIVATE_RESOURCE/versions/2")

    def get(*args, **kwargs):
        raise RefreshError(_PRIVATE, {"credential": _PRIVATE})

    _assert_cli(monkeypatch, capsys, lambda: cli._secret(SimpleNamespace(get=get), "INVITE_ROSTER_SECRET"),
                phase="wif", reason="google_credentials_failed")


def test_play_403_keeps_its_phase_through_outer_plan(monkeypatch, capsys):
    from contextlib import nullcontext

    monkeypatch.setattr(cli, "_session", lambda _: nullcontext(
        SimpleNamespace(get=lambda *args, **kwargs: _requests_failure(403))
    ))

    def operation():
        with cli.report_phase("plan"):
            return cli._resolve("android", "pro", None, {"version": "7"}, [], cloud=None)

    _assert_cli(monkeypatch, capsys, operation, phase="play", reason="http_error", status=403)


def test_asc_preserves_safe_reason_and_status(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_secret", lambda *args: b"{}")
    monkeypatch.setattr(cli, "_asc_client", lambda _: httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(401, text=_PRIVATE))
    ))
    _assert_cli(monkeypatch, capsys, lambda: cli._resolve(
        "ios", "pro", None, {"app_id": "123", "group_id": "private-group"}, [], cloud=None,
    ), phase="asc", reason="testflight_permission_denied", status=401)


def test_ledger_reports_operation_and_status_without_object_identifier(monkeypatch, capsys):
    def exists(**kwargs):
        raise Forbidden(_PRIVATE)

    ledger = cli.GCSLedger(SimpleNamespace(blob=lambda _: SimpleNamespace(exists=exists)), "pro")
    _assert_cli(monkeypatch, capsys, lambda: ledger.reserve(_PRIVATE, _PRIVATE),
                phase="ledger.reserve", reason="http_error", status=403)


def test_provider_retains_retry_semantics_with_redacted_status(monkeypatch):
    monkeypatch.setattr(mail.httpx, "post", lambda *args, **kwargs: httpx.Response(
        429, text=_PRIVATE, request=httpx.Request("POST", "https://private.test/resource"),
    ))
    result = mail.send("user@fixture.test", _PRIVATE, _PRIVATE, sender="sender@fixture.test",
                       idempotency_key=_PRIVATE, api_key=_PRIVATE)
    assert result["ok"] is False
    assert result["failure"].fields() == {"phase": "provider", "reason": "http_error", "http_status": 429}


def test_unexpected_redirect_is_not_followed_or_disclosed(monkeypatch, capsys):
    monkeypatch.setenv("INVITE_ROSTER_SECRET", "projects/sensitive-payload/secrets/PRIVATE_RESOURCE/versions/2")

    def get(*args, **kwargs):
        assert kwargs["allow_redirects"] is False
        response = _requests_failure(302)
        response.headers["Location"] = "https://private.test/resource"
        return response

    _assert_cli(monkeypatch, capsys, lambda: cli._secret(SimpleNamespace(get=get), "INVITE_ROSTER_SECRET"),
                phase="secret_manager.roster", reason="unexpected_http_redirect", status=302)


def test_regional_manifest_access_uses_its_regional_endpoint(monkeypatch):
    reference = "projects/fixture/locations/europe-west1/secrets/ASC_FIXTURE/versions/2"
    monkeypatch.setenv("INVITE_ASC_SECRET", reference)

    def get(url, **kwargs):
        assert url == f"https://secretmanager.europe-west1.rep.googleapis.com/v1/{reference}:access"
        assert kwargs["allow_redirects"] is False
        return SimpleNamespace(
            status_code=200, raise_for_status=lambda: None,
            json=lambda: {"payload": {"data": "e30="}},
        )

    assert cli._secret(SimpleNamespace(get=get), "INVITE_ASC_SECRET") == b"{}"
