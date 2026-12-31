import json
from datetime import datetime, timedelta, timezone

import pytest

from mobile_tester_invites import asc_auth, cli, mail, mail_copy
from mobile_tester_invites.plan import (
    InviteError, approval_code, deliver, make_plan, render_invitation, summary,
)
from mobile_tester_invites.play import PLAY_TARGETS, resolve_play


NOW = datetime.now(timezone.utc)
KEY = b"synthetic-key-for-tests-no-production"
ROSTER = {
    "schema": 1,
    "environment": "staging",
    "verified_at": NOW.isoformat(),
    "channels": {"android": {"version": "7"}, "ios": {"version": "0.1.5 (8)"}},
    "recipients": [
        {"email": "Dual@example.test", "locale": "es-ES", "platforms": ["android", "ios"], "sets": ["pilot"]},
        {"email": "android@example.test", "locale": "en", "platforms": ["android"]},
        {"email": "ios@example.test", "locale": "en", "platforms": ["ios"], "sets": ["pilot"]},
    ],
}


def resolve(platform, environment, version, channel, recipients, **kwargs):
    if version and version != channel["version"]:
        raise InviteError("unavailable")
    link = PLAY_TARGETS[environment][1] if platform == "android" else "https://testflight.apple.com/join/Synthetic"
    return channel["version"], link


def plan(roster=ROSTER, **changes):
    inputs = dict(environment="staging", platform="auto", selection="all", versions={}, resolve=resolve, now=NOW)
    return make_plan(roster, **(inputs | changes))


def test_auto_single_mail_per_account_with_the_right_versions_and_brand():
    invitations = plan()
    assert summary(invitations) == {
        "recipients": 3, "counts": {"android": 1, "android+ios": 1, "ios": 1},
        "versions": {"android": "7", "ios": "0.1.5 (8)"},
    }
    dual = invitations[1]
    subject, html = render_invitation("staging", dual)
    assert "Staging (pruebas)" in subject
    assert "Unirme a la prueba" in html
    assert "2. Instala Chispa&amp;Hoop · 7" in html
    assert "Guía TestFlight · 0.1.5 (8)" in html
    assert html.count('background-color:#ff8a3d;') == 3
    assert mail_copy.BRAND_IMAGE_SRC in html
    assert "@example.test" not in html
    subject, html = render_invitation("staging", invitations[0])
    assert "Staging (testing)" in subject
    assert "TestFlight" not in html
    assert "15 minutes" not in html


def test_subset_and_platform_restrict_the_same_attested_roster():
    assert len(plan(selection="pilot")) == 2
    assert len(plan(selection="pilot", platform="android", versions={"android": "7"})) == 1
    with pytest.raises(InviteError, match="empty_selection"):
        plan(selection="unknown")
    with pytest.raises(InviteError, match="unused_version"):
        plan(platform="android", versions={"ios": "8"})
    with pytest.raises(InviteError, match="unavailable"):
        plan(versions={"android": "6"})


def test_wrong_environment_stale_duplicate_or_malicious_destination_is_rejected():
    with pytest.raises(InviteError, match="invalid_roster_scope"):
        plan(environment="pro")
    with pytest.raises(InviteError, match="roster_verification_expired"):
        plan(now=NOW + timedelta(hours=13))
    row = ROSTER["recipients"][0]
    with pytest.raises(InviteError, match="invalid_roster_recipient"):
        plan(ROSTER | {"recipients": [row, row | {"email": row["email"].lower()}]})
    with pytest.raises(InviteError, match="invalid_store_destination"):
        plan(resolve=lambda *args: ("7", "https://play.google.com@invalid.example/install"))


def test_preview_is_stable_and_changes_with_eligibility_copy_or_version():
    full = approval_code(KEY, "staging", plan())
    assert full == approval_code(KEY, "staging", plan())
    assert full != approval_code(KEY, "staging", plan(selection="pilot"))
    assert full != approval_code(KEY, "pro", plan())
    changed = ROSTER | {"channels": ROSTER["channels"] | {"android": {"version": "8"}}}
    assert full != approval_code(KEY, "staging", plan(changed))


class MemoryLedger:
    def __init__(self):
        self.pending = {}
        self.sent = set()

    def reserve(self, identity, payload):
        if identity in self.sent:
            return "already_sent"
        if self.pending.setdefault(identity, payload) != payload:
            return "pending"
        return "send"

    def complete(self, identity):
        self.sent.add(identity)


def test_delivery_retries_same_key_and_never_resends_confirmed_messages():
    messages = plan()
    ledger = MemoryLedger()
    attempts = []

    def transport(to, subject, html, *, idempotency_key):
        attempts.append(idempotency_key)
        if len(attempts) == 1:
            return {"ok": False}
        return {"ok": True, "id": "provider-id"}

    def send():
        return deliver("staging", messages, key=KEY, sender="test@example.test", send=transport, ledger=ledger)

    assert send() == {"sent": 2, "already_sent": 0, "pending": 1}
    assert send() == {"sent": 1, "already_sent": 2, "pending": 0}
    assert attempts[0] == attempts[3]
    assert len(set(attempts)) == 3
    assert send() == {"sent": 0, "already_sent": 3, "pending": 0}
    assert len(attempts) == 4


def test_play_uses_correct_package_and_refuses_draft_older_or_unverified():
    urls = []

    def status(value):
        return f"RELEASE_LIFECYCLE_STATE_{value}"

    def releases(url):
        urls.append(url)
        return {"releases": [
            {"track": "qa", "releaseLifecycleState": status("PUBLISHED"), "activeArtifacts": [{"versionCode": 7}]},
            {"track": "qa", "releaseLifecycleState": status("DRAFT"), "activeArtifacts": [{"versionCode": 8}]},
        ]}

    for env in ["pro", "staging"]:
        package, link = PLAY_TARGETS[env]
        assert resolve_play(env, None, verified_version="7", get_json=releases) == ("7", link)
        assert f"/applications/{package}/tracks/qa/releases" in urls[-1]
    with pytest.raises(InviteError, match="unavailable"):
        resolve_play("pro", "6", verified_version="7", get_json=releases)
    with pytest.raises(InviteError, match="unavailable"):
        resolve_play("staging", None, verified_version="6", get_json=releases)


def test_cli_preview_has_no_secrets_or_delivery_and_stale_approval_cannot_send(monkeypatch, capsys):
    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    for suffix in ["ENVIRONMENT", "PLATFORM", "MODE", "SELECTION", "ANDROID_VERSION", "IOS_VERSION", "APPROVAL"]:
        monkeypatch.delenv(f"INVITE_{suffix}", raising=False)

    def fake_secret(_, variable):
        if variable == "INVITE_ROSTER_SECRET":
            return json.dumps(ROSTER).encode()
        assert variable == "INVITE_HMAC_SECRET"
        return KEY

    monkeypatch.setattr(cli, "_secret", fake_secret)
    monkeypatch.setattr(cli, "_session", lambda _: Session())
    monkeypatch.setattr(cli, "_resolve", resolve)
    monkeypatch.setattr(mail, "send", lambda *args, **kwargs: pytest.fail("unexpected send"))
    assert cli.run() == 0
    output = capsys.readouterr().out
    assert "Preview approval code:" in output
    assert "@example.test" not in output
    assert "testflight.apple.com" not in output
    monkeypatch.setenv("INVITE_MODE", "send")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("INVITE_APPROVAL", "stale")
    with pytest.raises(InviteError, match="send_requires_matching_preview"):
        cli.run()


def test_campaign_repeats_a_release_only_with_a_new_preview_and_campaign():
    messages = plan(selection="pilot")
    first = approval_code(KEY, "staging", messages, campaign="pilot-1")
    assert first != approval_code(KEY, "staging", messages, campaign="pilot-2")
    ledger = MemoryLedger()

    def send(*args, **kwargs):
        return {"ok": True, "id": "test-provider-id"}

    for campaign, expected in [("pilot-1", 2), ("pilot-1", 0), ("pilot-2", 2)]:
        result = deliver("staging", messages, key=KEY, sender="test@example.test",
                         send=send, ledger=ledger, campaign=campaign)
        assert result["sent"] == expected


def test_import_joins_private_exports_and_keeps_reusable_subset():
    from mobile_tester_invites.import_roster import import_roster

    roster = import_roster("staging", NOW.isoformat(), ROSTER["channels"], {
        "android": [{"email": "QA@example.test", "locale": "en", "sets": "pilot staff"}],
        "ios": [{"email": "qa@example.test", "sets": "pilot"}],
    })
    invitations = plan(roster, selection="pilot")
    assert len(invitations) == 1
    assert invitations[0].locale == "en"
    assert len(invitations[0].destinations) == 2


def test_play_uses_attested_display_name_only_with_matching_release():
    release = {
        "track": "qa",
        "releaseLifecycleState": "RELEASE_LIFECYCLE_STATE_PUBLISHED",
        "releaseName": "0.1.5 (7) · PRO · 29066d03",
        "activeArtifacts": [{"versionCode": 7}],
    }
    source = lambda _: {"releases": [release]}
    assert resolve_play("pro", "7", verified_version="7", verified_name="0.1.5", get_json=source)[0] == "0.1.5 (7)"
    with pytest.raises(InviteError, match="name_not_corroborated"):
        resolve_play("pro", None, verified_version="7", verified_name="0.1.6", get_json=source)


def test_cli_auto_dual_from_read_only_store_doubles_to_mocked_delivery(monkeypatch, capsys):
    import httpx

    from test_tester_invites_ios import APP, GROUP, fake_apple, reply, row

    dual = ROSTER["recipients"][0]
    roster = ROSTER | {
        "recipients": [dual],
        "channels": {
            "android": {"version": "7", "name": "0.1.5"},
            "ios": {"app_id": "123", "group_id": "private-group"},
        },
    }
    calls = []

    def play(request):
        assert request.method == "GET"
        assert request.url.host == "androidpublisher.googleapis.com"
        assert request.url.path.endswith("/com.chispahoop.app.staging/tracks/qa/releases")
        return httpx.Response(200, json={"releases": [{
            "track": "qa", "releaseName": "0.1.5 (7) · Staging · 29066d03",
            "releaseLifecycleState": "RELEASE_LIFECYCLE_STATE_PUBLISHED",
            "activeArtifacts": [{"versionCode": 7}],
        }]})

    def apple(request):
        if request.url.path == APP:
            return reply(row("apps", {"bundleId": "com.chispahoop.app.staging"}))
        if request.url.path == GROUP + "/betaTesters":
            return reply([row("betaTesters", {"email": dual["email"], "state": "ACCEPTED", "inviteType": "EMAIL"})])
        return None

    def secret(_, name):
        calls.append(name)
        return {
            "INVITE_ROSTER_SECRET": json.dumps(roster).encode(),
            "INVITE_HMAC_SECRET": KEY,
            "INVITE_ASC_SECRET": b'{"schema":1}',
            "INVITE_RESEND_SECRET": b"synthetic-resend",
        }[name]

    class ResponseTransport:
        def __init__(self):
            self.messages = []

        def send(self, to, subject, html, **kwargs):
            self.messages.append((to, subject, html))
            return {"ok": True, "id": "test-provider-id"}

    for key, value in {
        "INVITE_ENVIRONMENT": "staging", "INVITE_PLATFORM": "auto", "INVITE_MODE": "preview",
        "INVITE_SELECTION": "pilot", "INVITE_ANDROID_VERSION": "7", "INVITE_IOS_VERSION": "0.1.5 (8)",
        "INVITE_CAMPAIGN": "pilot-1", "INVITE_SENDER": "pilot@example.test",
        "GITHUB_REF": "refs/heads/main", "GITHUB_SHA": "synthetic",
    }.items():
        monkeypatch.setenv(key, value)
    class PlaySession(httpx.Client):
        def get(self, url, *, timeout, allow_redirects):
            return super().get(url, timeout=timeout, follow_redirects=allow_redirects)

    monkeypatch.setattr(cli, "_session", lambda scope: PlaySession(transport=httpx.MockTransport(play)))
    monkeypatch.setattr(cli, "_secret", secret)
    def scoped_client(bundle, *, environment, target):
        assert bundle == {"schema": 1}
        assert environment == "staging"
        assert target.bundle_id == "com.chispahoop.app.staging"
        assert target.app_id == "123" and target.group_id == "private-group"
        return fake_apple(apple)

    monkeypatch.setattr(asc_auth, "scoped_asc_client", scoped_client)
    assert cli.run() == 0
    preview = capsys.readouterr().out
    assert '"android+ios": 1' in preview
    assert '"android": "0.1.5 (7)"' in preview and '"ios": "0.1.5 (8)"' in preview
    assert "@example.test" not in preview
    assert "INVITE_RESEND_SECRET" not in calls
    monkeypatch.setenv("INVITE_MODE", "send")
    monkeypatch.setenv("INVITE_APPROVAL", preview.split("Preview approval code: ")[1].strip())
    monkeypatch.setenv("INVITE_LEDGER_BUCKET", "synthetic")
    # Replace storage Client before run imports it. No API credentials or network.
    import sys
    from types import ModuleType, SimpleNamespace

    monkeypatch.setitem(sys.modules, "google.cloud.storage",
                        SimpleNamespace(Client=lambda: SimpleNamespace(bucket=lambda _: None)))
    mock_cloud = ModuleType("google.cloud")
    mock_cloud.storage = sys.modules["google.cloud.storage"]
    monkeypatch.setitem(sys.modules, "google.cloud", mock_cloud)
    ledger = MemoryLedger()
    monkeypatch.setattr(cli, "GCSLedger", lambda *args: ledger)
    transport = ResponseTransport()
    monkeypatch.setattr(mail, "send", transport.send)

    assert cli.run() == 0
    assert cli.run() == 0
    assert len(transport.messages) == 1
    address, _, html = transport.messages[0]
    assert address == dual["email"].lower()
    assert "0.1.5 (7)" in html and "0.1.5 (8)" in html
    assert 'href="https://testflight.apple.com/"' in html
    assert "acepta primero el correo de invitación de Apple" in html
    assert "@example.test" not in capsys.readouterr().out


def test_gcs_ledger_recovers_uncertain_attempt_within_window_only():
    from google.api_core.exceptions import PreconditionFailed

    objects = {}

    class Blob:
        def __init__(self, path):
            self.path = path

        def exists(self, **kwargs):
            return self.path in objects

        def upload_from_string(self, contents, *, if_generation_match, timeout):
            assert if_generation_match == 0
            if self.exists():
                raise PreconditionFailed("already exists")
            objects[self.path] = (contents, NOW)

        def reload(self, **kwargs):
            _, self.time_created = objects[self.path]

        def download_as_text(self, **kwargs):
            return objects[self.path][0]

    class Bucket:
        blob = Blob

    ledger = cli.GCSLedger(Bucket(), "staging")
    assert ledger.reserve("a", "candidate") == "send"
    assert ledger.reserve("a", "different") == "pending"
    assert ledger.reserve("a", "candidate") == "send"
    path, = objects
    objects[path] = ("candidate", NOW - timedelta(hours=23))
    assert ledger.reserve("a", "candidate") == "pending"
    ledger.complete("a")
    ledger.complete("a")
    assert ledger.reserve("a", "candidate") == "already_sent"
    assert cli.GCSLedger(Bucket(), "pro").reserve("a", "candidate") == "send"


def test_workflow_uses_only_the_fixed_local_runner_pool():
    from pathlib import Path
    import re

    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/mobile-tester-invites.yml").read_text()
    jobs = workflow.split("\njobs:\n", 1)[1]
    assert re.findall(r"^  ([a-z0-9-]+):\s*$", jobs, flags=re.M) == ["invitations"]
    assert re.findall(r"^    runs-on: (.+)$", jobs, flags=re.M) == [
        "[self-hosted, macOS, ARM64, development]",
    ]
    assert not re.search(r"^    (uses|needs|strategy):", jobs, flags=re.M)
    assert "ubuntu-latest" not in jobs and "pick-runner" not in jobs
    assert "PyJWT" not in jobs
    assert "if: github.ref == 'refs/heads/main'" in jobs
    assert jobs.index("ci_python_venv.sh create") < jobs.index("python -m pip install")
    assert re.search(r"if: always\(\)\s+run: bash scripts/ci_python_venv.sh cleanup", jobs)


def test_ported_mail_uses_same_branded_cid_and_provider_idempotency(monkeypatch, caplog):
    import base64

    invite = plan()[1]
    subject, html = render_invitation("staging", invite)
    captured = {}

    def send(url, *, headers, json, timeout):
        captured.update(url=url, headers=headers, payload=json, timeout=timeout)

        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"id": "simulated"}

        return Response()

    monkeypatch.setattr(mail.httpx, "post", send)
    assert mail.send(invite.address, subject, html, sender="sender@example.test",
                     idempotency_key="test-key", api_key="synthetic") == {"ok": True, "id": "simulated"}
    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["headers"]["Idempotency-Key"] == "test-key"
    logo = captured["payload"]["attachments"][0]
    assert logo["content_id"] == "chispa-mail-v1"
    assert base64.b64decode(logo["content"]).startswith(b"\x89PNG")

    def fail(*args, **kwargs):
        raise RuntimeError("sensitive provider diagnostics")

    monkeypatch.setattr(mail.httpx, "post", fail)
    result = mail.send(invite.address, subject, html, sender="sender@example.test",
                       idempotency_key="test-key", api_key="synthetic")
    assert result["ok"] is False
    assert result["failure"].fields() == {"phase": "provider", "reason": "operation_failed"}
    assert "sensitive provider diagnostics" not in caplog.text
    assert invite.address not in caplog.text


@pytest.mark.parametrize(("selection", "store_images"), [
    ("android", {"google-play-v1": "google-play.png"}),
    ("ios", {"apple-ios-v1": "apple-ios.png"}),
    ("dual", {"google-play-v1": "google-play.png", "apple-ios-v1": "apple-ios.png"}),
])
def test_each_invite_attaches_only_its_rendered_pngs(monkeypatch, selection, store_images):
    import base64
    from importlib.resources import files

    import httpx

    invite = next(i for i in plan() if i.address.startswith(selection + "@"))
    subject, html = render_invitation("staging", invite)
    path_and_text = {
        "android": ("Unirme a la prueba" if invite.locale == "es-ES" else "Join the test",
                    PLAY_TARGETS["staging"][1], "google-play-v1"),
        "ios": ("Guía TestFlight · 0.1.5 (8)" if invite.locale == "es-ES" else "TestFlight guide · 0.1.5 (8)",
                "https://testflight.apple.com/join/Synthetic", "apple-ios-v1"),
    }
    for platform, _, _ in invite.destinations:
        label, link, cid = path_and_text[platform]
        assert f'href="{link}"' in html
        assert f'<img src="cid:{cid}" width="22" height="22" alt=""' in html
        assert f"{label}</span>" in html
    assert html.count('width="22" height="22" alt=""') == len(store_images) + ("google-play-v1" in store_images)
    assert 'src="https://' not in html

    def send(url, *, json, **kwargs):
        attachments = json["attachments"]
        by_id = {attachment["content_id"]: attachment for attachment in attachments}
        expected = {"chispa-mail-v1": "chispa-mail-v1.png", **store_images}
        assert len(attachments) == len(expected)
        assert set(by_id) == set(expected)
        for cid, filename in expected.items():
            attachment = by_id[cid]
            assert attachment["filename"] == filename
            assert attachment["content_type"] == "image/png"
            assert base64.b64decode(attachment["content"]) == files(mail.__package__).joinpath(filename).read_bytes()
        return httpx.Response(200, json={"id": "simulated"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(mail.httpx, "post", send)
    assert mail.send(invite.address, subject, html, sender="sender@example.test",
                     idempotency_key="test-key", api_key="synthetic") == {"ok": True, "id": "simulated"}


@pytest.mark.parametrize(("environment", "package"), [
    ("pro", "com.chispahoop.app"),
    ("staging", "com.chispahoop.app.staging"),
])
def test_invite_opens_join_and_install_links_in_order(environment, package):
    invites = plan(ROSTER | {"environment": environment}, environment=environment)
    for invite in invites:
        _, html = render_invitation(environment, invite)
        _, join_url = PLAY_TARGETS[environment]
        join_link = f'href="{join_url}"'
        install_link = f'href="https://play.google.com/store/apps/details?id={package}"'
        if invite.address.startswith("ios@"):
            assert join_link not in html and install_link not in html
        else:
            assert html.index(join_link) < html.index(install_link)
            assert ("Instalar desde Google Play" if invite.locale == "es-ES" else "Install from Google Play") in html


def test_android_instructions_surround_opt_in_and_precede_installation():
    for invite in plan():
        _, html = render_invitation("staging", invite)
        if invite.address.startswith("ios@"):
            assert "1. Accept" not in html and "2. Install" not in html
            continue
        steps = (
            ("1. Acepta", "participar como tester", "vuelve a este correo", "Unirme a la prueba",
             "2. Instala", "misma cuenta", "Instalar desde Google Play")
            if invite.locale == "es-ES" else
            ("1. Accept", "join as a tester", "return to this email", "Join the test",
             "2. Install", "same account", "Install from Google Play")
        )
        offsets = [html.index(step) for step in steps]
        assert offsets == sorted(offsets)


def _alpha_roster():
    return dict(ROSTER, environment="pro", channels={"android": {"track": "alpha", "version": "11"}},
                recipients=[dict(row, sets=["pro_android_alpha"]) for row in ROSTER["recipients"]])


def test_alpha_android_only_templates_and_links():
    def closed(*args):
        return "0.1.5 (11)", "https://play.google.com/apps/testing/com.chispahoop.app"
    invites = plan(_alpha_roster(), environment="pro", platform="android", selection="pro_android_alpha",
                   resolve=closed)
    assert len(invites) == 2
    for invite in invites:
        subject, html = render_invitation("pro", invite)
        assert "Android" in subject
        assert html.count('cid:google-play-v1') == 2
        assert html.index(closed()[1]) < html.index("store/apps/details?id=com.chispahoop.app")
        assert "internaltest" not in html and "TestFlight" not in html
        assert ("Elemento no encontrado" if invite.locale == "es-ES" else "Item not found") in html


@pytest.mark.parametrize("env,platform,selection,track", [
    ("staging", "android", "pro_android_alpha", "alpha"),
    ("pro", "auto", "pro_android_alpha", "alpha"),
    ("pro", "android", "all", "alpha"),
    ("pro", "android", "pro_android_alpha", "internal"),
    ("pro", "android", "pro_android_alpha", "alpha"),
])
def test_alpha_plan_rejects_mismatched_selection_track_or_internal_url(env, platform, selection, track):
    roster = _alpha_roster()
    roster["environment"] = env
    roster["channels"]["android"]["track"] = track
    with pytest.raises(InviteError, match="play_alpha_"):
        plan(roster, environment=env, platform=platform, selection=selection)


def test_iphone_guide_only_before_enrollment():
    def unexpected(*args):
        pytest.fail("No Apple or Play call for the setup guide")

    cohort = dict(ROSTER, environment="pro", purpose="pro_ios_guide",
                  channels={"ios": {"guide_only": True}},
                  recipients=[dict(email=f"{lang}@example.test", sets=["pro_ios_guide"],
                                   locale=lang, platforms=["ios"]) for lang in ["es-ES", "en"]])
    opts = dict(environment="pro", platform="ios", selection="pro_ios_guide", resolve=unexpected)
    invitations = plan(cohort, **opts)
    assert len(invitations) == 2
    for invite in invitations:
        subject, body = render_invitation("pro", invite)
        assert "iPhone" in subject and "cid:testflight-guide" in body
        assert body.count("https://apps.apple.com/app/id899247664") == 1
        assert "join/" not in body and "google-play" not in body and "Jornada 1" not in body
        assert body.index("2. ") < body.index("3. ") < body.index("4. ")
        assert ("cierra TestFlight" if invite.locale == "es-ES" else "close TestFlight") in body
    for changes in (dict(platform="auto"), dict(platform="android"), dict(selection="all"),
                    dict(versions={"ios": "8"})):
        with pytest.raises(InviteError):
            plan(cohort, **(opts | changes))
    for changes in (dict(purpose="other"), dict(channels={"ios": {"external": True}})):
        with pytest.raises(InviteError):
            plan(cohort | changes, **opts)
    with pytest.raises(InviteError):
        plan(cohort | dict(environment="staging"), **(opts | dict(environment="staging")))


def test_mission_1_one_email_per_address_without_store_links():
    name = "pro_mission_1"
    roster = dict(ROSTER, environment="pro", purpose=name, channels={"mission": 1},
                  recipients=[dict(row, locale="es-ES", sets=[name]) for row in ROSTER["recipients"]])
    args = dict(environment="pro", platform="auto", selection=name, versions={}, resolve=None, now=NOW)
    plan = make_plan(roster, **args)
    assert len(plan) == 3
    subject, html = render_invitation("pro", plan[0])
    assert "Jornada 1" in subject and "Beta Tester" in html and "👍👎" in html
    assert "cid:chispa-mail-v1" in html and "WhatsApp" not in html and "https://" not in html
    for changes in (dict(selection="all"), dict(platform="ios"), dict(versions={"android": "11"})):
        with pytest.raises(InviteError):
            make_plan(roster, **{**args, **changes})
    with pytest.raises(InviteError):
        make_plan(dict(roster, purpose=None), **args)


def test_mission_2_one_message_per_address_and_isolated_approval():
    def mission(n):
        name = f"pro_mission_{n}"
        roster = dict(ROSTER, environment="pro", purpose=name, channels={"mission": n},
                      recipients=[dict(row, locale="es-ES", sets=[name]) for row in ROSTER["recipients"]])
        return roster, dict(environment="pro", platform="auto", selection=name,
                            versions={}, resolve=None, now=NOW)

    roster, args = mission(2)
    plan = make_plan(roster, **args)
    assert len(plan) == len({row.address for row in plan}) == 3
    subject, html = render_invitation("pro", plan[0])
    assert subject == "Chispa&Hoop · Misión 2 — Planifica tu temporada" and "Jornada 1" not in html
    for part in ("Planificación", "frecuencia semanal", "calendario de competición",
                 "Hoopie", "misión 3", "👍👎", "cid:chispa-mail-v1"):
        assert part in html
    previous, first = mission(1)
    assert approval_code(KEY, "pro", plan) != approval_code(KEY, "pro", make_plan(previous, **first))
    for changes in (dict(selection="all"), dict(platform="android"), dict(environment="staging"),
                    dict(selection="pro_mission_1"), dict(versions={"ios": "9"})):
        with pytest.raises(InviteError):
            make_plan(roster, **{**args, **changes})
    with pytest.raises(InviteError):
        make_plan(dict(roster, channels={"mission": 1}), **args)
    current, third_args = mission(3)
    third_plan = make_plan(current, **third_args)
    assert len({row.address for row in third_plan}) == len(third_plan) == 3
    assert approval_code(KEY, "pro", third_plan) != approval_code(KEY, "pro", plan)
    subject, html = render_invitation("pro", third_plan[0])
    assert subject == "Chispa&Hoop · Misión 3 — Diseña y dirige tus entrenamientos"
    for part in ("3 objetivos de baloncesto y 2 físicos", "90 minutos", "informe de asistencia",
                 "Sin planificación", "manualmente", "👍👎", "cid:chispa-mail-v1"):
        assert part in html
    fourth, fourth_args = mission(4)
    fourth_plan = make_plan(fourth, **fourth_args)
    assert len({row.address for row in fourth_plan}) == len(fourth_plan) == 3
    assert approval_code(KEY, "pro", fourth_plan) != approval_code(KEY, "pro", third_plan)
    subject, html = render_invitation("pro", fourth_plan[0])
    assert subject == "Chispa&Hoop · Misión 4 — De la pizarra a la crónica ②"
    assert html.index("5–2") < html.index("Consulta el Flash Report") < html.index("<b>Finalizar partido</b>")
    for part in ("Empezar partido", "5–2", "Resumen", "<b>Flash</b>", "Valoración del partido", "Smart redactará",
                 "Finalizar partido y generar crónica", "Ver crónica", "Tu opinión", "cid:chispa-mail-v1"):
        assert part in html
    with pytest.raises(InviteError):
        make_plan(fourth, **third_args)
    unknown, fifth_args = mission(5)
    with pytest.raises(InviteError):
        make_plan(unknown, **fifth_args)
