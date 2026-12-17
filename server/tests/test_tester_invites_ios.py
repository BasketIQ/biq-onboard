import httpx
import pytest

from mobile_tester_invites import testflight as ios

RECIPIENT = "qa@example.test"
APP = "/v1/apps/123"
GROUP = "/v1/betaGroups/private-group"
BUILD = "/v1/builds/build-one"
TARGETS = {"pro": ios.TestFlightTarget("123", "test.example.app", "private-group")}


def row(kind, attributes, identifier="item"):
    return {"type": kind, "id": identifier, "attributes": attributes}


def reply(data, **rest):
    return httpx.Response(200, json={"data": data, **rest})


def fake_apple(override=None):
    def handle(request):
        assert request.method == "GET"
        assert request.url.host == "api.appstoreconnect.apple.com"
        if override:
            result = override(request)
            if result is not None:
                return result
        match request.url.path:
            case p if p == APP:
                return reply(row("apps", {"bundleId": "test.example.app"}))
            case p if p == APP + "/betaGroups":
                return reply([row("betaGroups", {"isInternalGroup": True, "publicLinkEnabled": None}, "private-group")])
            case p if p == GROUP + "/builds":
                return reply([row("builds", {
                    "version": "8", "processingState": "VALID", "expired": False, "buildAudienceType": "INTERNAL_ONLY",
                }, "build-one")])
            case p if p == BUILD + "/preReleaseVersion":
                return reply(row("preReleaseVersions", {"version": "0.1.5", "platform": "IOS"}))
            case p if p == BUILD + "/buildBetaDetail":
                return reply(row("buildBetaDetails", {"internalBuildState": "IN_BETA_TESTING"}))
            case p if p == GROUP + "/betaTesters":
                return reply([row("betaTesters", {"email": RECIPIENT, "state": "INVITED", "inviteType": "EMAIL"})])
        pytest.fail(f"unexpected path {request.url.path}")

    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.mark.parametrize("version", ["0.1.5 (8)", None])
def test_private_reminder_returns_generic_apple_help(version):
    with fake_apple() as client:
        assert ios.resolve("pro", version, targets=TARGETS, recipients=[" QA@example.test "], client=client) == (
            "0.1.5 (8)", "https://testflight.apple.com/",
        )


@pytest.mark.parametrize(("path", "response", "code"), [
    (APP, httpx.Response(403, json={"detail": "private-value"}), "testflight_permission_denied"),
    (APP, reply(row("apps", {"bundleId": "test.example.historical"})), "testflight_app_mismatch"),
    (APP + "/betaGroups", reply([row("betaGroups", {
        "isInternalGroup": False, "publicLinkEnabled": True, "publicLink": "https://testflight.apple.com/join/private",
    }, "private-group")]), "testflight_private_group_missing"),
    (BUILD + "/buildBetaDetail", reply(row("buildBetaDetails", {
        "internalBuildState": "READY_FOR_BETA_TESTING",
    })), "testflight_build_unavailable"),
    (GROUP + "/betaTesters", reply([row("betaTesters", {
        "email": RECIPIENT, "state": "REVOKED", "inviteType": "EMAIL",
    })]), "testflight_tester_not_eligible"),
    (GROUP + "/betaTesters", reply([row("betaTesters", {
        "email": RECIPIENT, "state": "ACCEPTED", "inviteType": "PUBLIC_LINK",
    })]), "testflight_tester_not_eligible"),
    (GROUP + "/betaTesters", reply([], links={
        "next": "https://not-apple.example/v1/betaGroups/private-group/betaTesters?cursor=abc",
    }), "testflight_invalid_response"),
])
def test_failures_have_fixed_messages(path, response, code):
    with fake_apple(lambda request: response if request.url.path == path else None) as client:
        with pytest.raises(ios.TestFlightResolutionError) as error:
            ios.resolve("pro", "0.1.5 (8)", targets=TARGETS, recipients=[RECIPIENT], client=client)
    assert str(error.value) == code


def test_second_page_of_beta_testers_and_all_requested_members_required():
    def pagination(request):
        if request.url.path == GROUP + "/betaTesters" and "cursor" not in request.url.params:
            return reply([], links={"next": f"https://api.appstoreconnect.apple.com{GROUP}/betaTesters?cursor=next"})
        return None

    with fake_apple(pagination) as client:
        assert ios.resolve("pro", None, targets=TARGETS, recipients=[RECIPIENT], client=client)[0] == "0.1.5 (8)"
        with pytest.raises(ios.TestFlightResolutionError, match="testflight_tester_not_eligible"):
            ios.resolve("pro", None, targets=TARGETS, recipients=[RECIPIENT, "other@example.test"], client=client)


def test_wrong_marketing_version_and_missing_roster_fail_closed():
    with fake_apple() as client:
        with pytest.raises(ios.TestFlightResolutionError, match="testflight_build_unavailable"):
            ios.resolve("pro", "0.1.4 (8)", targets=TARGETS, recipients=[RECIPIENT], client=client)
        with pytest.raises(ios.TestFlightResolutionError, match="testflight_recipients_required"):
            ios.resolve("pro", None, targets=TARGETS, recipients=[], client=client)


def test_multiple_eligible_builds_pick_the_latest_deterministically():
    def current_builds(request):
        if request.url.path == GROUP + "/builds":
            return reply([
                row("builds", {
                    "version": number, "processingState": "VALID", "expired": False,
                    "buildAudienceType": "APP_STORE_ELIGIBLE",
                }, identifier)
                for number, identifier in (("8", "build-one"), ("10", "build-two"))
            ])
        if request.url.path == "/v1/builds/build-two/preReleaseVersion":
            return reply(row("preReleaseVersions", {"version": "0.1.5", "platform": "IOS"}))
        if request.url.path == "/v1/builds/build-two/buildBetaDetail":
            return reply(row("buildBetaDetails", {"internalBuildState": "IN_BETA_TESTING"}))
        return None

    with fake_apple(current_builds) as client:
        assert ios.resolve("pro", None, targets=TARGETS, recipients=[RECIPIENT], client=client)[0] == "0.1.5 (10)"
        assert ios.resolve("pro", "0.1.5 (10)", targets=TARGETS, recipients=[RECIPIENT], client=client)[0] == "0.1.5 (10)"


@pytest.mark.parametrize("state,public,audience,active,ok", [
    ("INSTALLED", False, "APP_STORE_ELIGIBLE", True, True),
    ("ACCEPTED", False, "APP_STORE_ELIGIBLE", True, True),
    ("INVITED", False, "APP_STORE_ELIGIBLE", True, False),
    ("INSTALLED", True, "APP_STORE_ELIGIBLE", True, False),
    ("INSTALLED", False, "INTERNAL_ONLY", True, False),
    ("INSTALLED", False, "APP_STORE_ELIGIBLE", False, False),
])
def test_private_external_reminders(state, public, audience, active, ok):
    from dataclasses import replace
    from mobile_tester_invites import plan

    def override(request):
        path = request.url.path
        if path == APP + "/betaGroups":
            return reply([row("betaGroups", {"isInternalGroup": False, "publicLinkEnabled": public}, "private-group")])
        if path == GROUP + "/builds":
            return reply([row("builds", {
                "version": "8", "processingState": "VALID", "expired": False, "buildAudienceType": audience,
            }, "build-one")])
        if path == BUILD + "/buildBetaDetail":
            assert request.url.params["fields[buildBetaDetails]"] == "externalBuildState"
            return reply(row("buildBetaDetails", {
                "externalBuildState": "IN_BETA_TESTING" if active else "EXPIRED",
            }))
        if path == GROUP + "/betaTesters":
            return reply([row("betaTesters", {"email": RECIPIENT, "state": state, "inviteType": "EMAIL"})])

    targets = {"pro": replace(TARGETS["pro"], external=True)}
    with fake_apple(override) as client:
        if not ok:
            with pytest.raises(ios.TestFlightResolutionError):
                ios.resolve("pro", None, targets=targets, recipients=[RECIPIENT], client=client)
            return
        version, url = ios.resolve("pro", None, targets=targets, recipients=[RECIPIENT], client=client)
        assert url == ios.TESTFLIGHT_STORE
        invite = plan.Invitation(RECIPIENT, "es-ES", (("ios", version, url),))
        content = str(plan.render_invitation("pro", invite))
        assert "Abre TestFlight" in content and "acepta primero" not in content
