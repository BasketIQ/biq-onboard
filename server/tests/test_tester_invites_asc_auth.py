import base64
import copy
import json

import httpx
import pytest

from mobile_tester_invites import asc_auth, generate_asc_tokens as generator, testflight

ISSUED = 1_800_000_000
EXPIRY = ISSUED + 900
TARGET = testflight.TestFlightTarget("123", "com.chispahoop.app.staging", "group-staging")
APP = "/v1/apps/123"
GROUP = "/v1/betaGroups/group-staging"
BUILD = "/v1/builds/build-one"


def segment(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def signed(scope, issued=ISSUED, expiry=EXPIRY):
    fields = {"iss": "dummy-issuer", "iat": issued, "exp": expiry,
              "aud": "appstoreconnect-v1", "scope": [scope]}
    header = {"alg": "ES256", "typ": "JWT", "kid": "dummy-key"}
    return ".".join((segment(json.dumps(header).encode()), segment(json.dumps(fields).encode()), segment(bytes(64))))


def row(kind, attributes, identifier="item"):
    return {"type": kind, "id": identifier, "attributes": attributes}


def reply(data, **rest):
    return httpx.Response(200, json={"data": data, **rest})


def fake_apple(request):
    resource = asc_auth.apple_resource(request)
    claims = asc_auth._claims(request.headers["Authorization"].removeprefix("Bearer "))
    assert claims["scope"] == ["GET " + resource]
    if request.url.path == APP:
        return reply(row("apps", {"bundleId": TARGET.bundle_id}))
    if request.url.path == APP + "/betaGroups":
        return reply([row("betaGroups", {"isInternalGroup": True, "publicLinkEnabled": False}, TARGET.group_id)])
    if request.url.path == GROUP + "/builds":
        return reply([row("builds", {
            "version": "8", "processingState": "VALID", "expired": False, "buildAudienceType": "INTERNAL_ONLY",
        }, "build-one")])
    if request.url.path == BUILD + "/preReleaseVersion":
        return reply(row("preReleaseVersions", {"version": "0.1.5", "platform": "IOS"}))
    if request.url.path == BUILD + "/buildBetaDetail":
        return reply(row("buildBetaDetails", {"internalBuildState": "IN_BETA_TESTING"}))
    if request.url.path == GROUP + "/betaTesters":
        if "cursor" not in request.url.params:
            return reply([], links={"next": f"https://{asc_auth.APPLE_HOST}{resource}&cursor=second"})
        return reply([row("betaTesters", {"email": "qa@example.test", "state": "INVITED", "inviteType": "EMAIL"})])
    pytest.fail("unexpected request")


@pytest.fixture
def package():
    bundle, label = generator.build_token_package(
        environment="staging", target=TARGET, recipients=["qa@example.test"], version=None,
        sign=signed, now=lambda: ISSUED, transport=httpx.MockTransport(fake_apple),
    )
    assert label == "0.1.5 (8)"
    assert len(bundle["requests"]) == 7
    assert bundle["expires_at"] - bundle["issued_at"] == 900
    return bundle


def test_generated_package_runs_the_resolver_with_pagination(package):
    auth = asc_auth.ScopedASCAuth(package, environment="staging", target=TARGET, now=lambda: ISSUED)
    with httpx.Client(auth=auth, transport=httpx.MockTransport(fake_apple)) as client:
        assert testflight.resolve(
            "staging", None, targets={"staging": TARGET}, recipients=["qa@example.test"], client=client,
        )[0] == "0.1.5 (8)"


@pytest.mark.parametrize(("method", "url"), [
    ("POST", f"https://{asc_auth.APPLE_HOST}{APP}?fields[apps]=bundleId"),
    ("GET", f"https://elsewhere.example{APP}?fields[apps]=bundleId"),
    ("GET", f"http://{asc_auth.APPLE_HOST}{APP}?fields[apps]=bundleId"),
    ("GET", f"https://{asc_auth.APPLE_HOST}:8443{APP}?fields[apps]=bundleId"),
    ("GET", f"https://{asc_auth.APPLE_HOST}{APP}?fields[apps]=name"),
    ("GET", f"https://{asc_auth.APPLE_HOST}{GROUP}/betaTesters?fields[betaTesters]=email,inviteType,state&cursor=new"),
    ("GET", f"https://operator@{asc_auth.APPLE_HOST}{APP}?fields[apps]=bundleId"),
])
def test_mismatched_destination_stops_before_transport(package, method, url):
    auth = asc_auth.ScopedASCAuth(package, environment="staging", target=TARGET, now=lambda: ISSUED)
    with httpx.Client(auth=auth, transport=httpx.MockTransport(lambda _: pytest.fail("unexpected HTTP"))) as client:
        with pytest.raises(testflight.TestFlightResolutionError, match="testflight_token_destination_denied"):
            client.request(method, url)


def test_token_expiration_is_rechecked_before_network(package):
    clock = [ISSUED]
    auth = asc_auth.ScopedASCAuth(package, environment="staging", target=TARGET, now=lambda: clock[0])
    clock[0] = EXPIRY
    with httpx.Client(auth=auth, transport=httpx.MockTransport(lambda _: pytest.fail("unexpected HTTP"))) as client:
        with pytest.raises(testflight.TestFlightResolutionError, match="testflight_token_bundle_expired"):
            client.get(f"https://{asc_auth.APPLE_HOST}{APP}?fields[apps]=bundleId")
    with pytest.raises(testflight.TestFlightResolutionError, match="testflight_token_bundle_expired"):
        asc_auth.ScopedASCAuth(package, environment="staging", target=TARGET, now=lambda: EXPIRY)


def test_cannot_use_package_in_other_environment_or_for_other_group(package):
    for environment, target in (
        ("pro", testflight.TestFlightTarget("999", "com.chispahoop.app", "group-pro")),
        ("staging", testflight.TestFlightTarget("123", TARGET.bundle_id, "other-group")),
    ):
        with pytest.raises(testflight.TestFlightResolutionError, match="testflight_invalid_token_bundle"):
            asc_auth.ScopedASCAuth(package, environment=environment, target=target, now=lambda: ISSUED)


@pytest.mark.parametrize("kind", ["scope", "exp", "destination", "legacy"])
def test_wider_tokens_and_private_key_format_are_rejected(package, kind):
    package = copy.deepcopy(package)
    resource = next(iter(package["requests"]))
    if kind == "scope":
        package["requests"][resource] = signed("GET /v1/apps")
    elif kind == "exp":
        package["requests"][resource] = signed("GET " + resource, expiry=EXPIRY + 1)
    elif kind == "destination":
        package["requests"]["/v1/apps/999?fields[apps]=bundleId"] = signed("GET /v1/apps/999?fields[apps]=bundleId")
    else:
        package["private_key"] = "mock-key"
    with pytest.raises(testflight.TestFlightResolutionError, match="testflight_invalid_token_bundle"):
        asc_auth.ScopedASCAuth(package, environment="staging", target=TARGET, now=lambda: ISSUED)


def test_upload_uses_stdin_only_and_environment_specific_secret(package, monkeypatch, capsys):
    def run(command, *, input, stdout, stderr, check, timeout):
        assert json.loads(input) == package
        assert command == ["gcloud", "secrets", "versions", "add",
                           "BIQ_ONBOARD_INVITES_STAGING_ASC", "--project=test-project",
                           "--data-file=-", "--quiet", "--format=value(name)", "--location=europe-west1"]
        assert stdout == generator.subprocess.PIPE and stderr == generator.subprocess.DEVNULL
        assert check is True and timeout == 30
        return generator.subprocess.CompletedProcess(command, 0, stdout=b"projects/project/secrets/secret/versions/3\n")

    monkeypatch.setattr(generator.subprocess, "run", run)
    assert generator._add_secret_version(
        bundle=package, environment="staging", project="test-project", location="europe-west1",
    ) == 3
    assert capsys.readouterr().out == ""
    with pytest.raises(ValueError, match="wrong_asc_secret_environment"):
        generator._add_secret_version(bundle=package, environment="pro", project="test-project", location=None)
