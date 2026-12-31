"""Manual tester invitations. All operator-visible results are aggregate."""

import hashlib
from importlib.resources import files
import hmac
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .diagnostics import InviteError
from .mail_copy import render_email
from .locales import normalize_locale
from .play import PLAY_TARGETS, PRO_ALPHA_URL
from .testflight import TESTFLIGHT_STORE

MISSIONS = {
    "pro_mission_1": (1, "Jornada 1 — Crea tus dos primeros equipos"),
    "pro_mission_2": (2, "Misión 2 — Planifica tu temporada"),
    "pro_mission_3": (3, "Misión 3 — Diseña y dirige tus entrenamientos"),
    "pro_mission_4": (4, "Misión 4 — De la pizarra a la crónica ②"),
}
IOS_GUIDE = "pro_ios_guide"
PLATFORMS = ("android", "ios")
_MAX_ATTESTATION_AGE = timedelta(hours=12)
_EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_VERSION = re.compile(r"[0-9][0-9. ()-]{0,39}")


@dataclass(frozen=True)
class Invitation:
    address: str = field(repr=False)
    locale: str
    destinations: tuple[tuple[str, str, str], ...] = field(repr=False)


def _select(roster: dict, environment: str, selection: str, now: datetime) -> tuple[dict, list[dict]]:
    if roster.get("schema") != 1 or roster.get("environment") != environment:
        raise InviteError("invalid_roster_scope")
    verified = datetime.fromisoformat(roster["verified_at"])
    if verified.tzinfo is None or not timedelta(0) <= now - verified <= _MAX_ATTESTATION_AGE:
        raise InviteError("roster_verification_expired")
    if len(roster["recipients"]) > 500:
        raise InviteError("roster_too_large")
    seen = set()
    selected = []
    for row in roster["recipients"]:
        address = row["email"].strip().lower()
        entitlements = row["platforms"]
        if (not _EMAIL.fullmatch(address) or len(address) > 254 or address in seen
                or not entitlements or set(entitlements) - set(PLATFORMS)
                or len(set(entitlements)) != len(entitlements)
                or any(not _ID.fullmatch(group) or group == "all" for group in row.get("sets", []))):
            raise InviteError("invalid_roster_recipient")
        seen.add(address)
        if selection == "all" or selection in row.get("sets", []):
            selected.append({**row, "email": address, "locale": normalize_locale(row["locale"])})
    if not selected:
        raise InviteError("empty_selection")
    return roster["channels"], selected


def make_plan(
    roster: dict, *, environment: str, platform: str, selection: str,
    versions: dict[str, str | None], resolve: Callable,
    now: datetime | None = None,
) -> list[Invitation]:
    channels, rows = _select(roster, environment, selection, now or datetime.now(timezone.utc))
    if selection.startswith("pro_mission_") or str(roster.get("purpose")).startswith("pro_mission_"):
        if (selection not in MISSIONS or roster.get("purpose") != selection
                or (environment, platform) != ("pro", "auto") or any(versions.values())
                or channels != {"mission": MISSIONS[selection][0]} or len(rows) != len(roster["recipients"])
                or any(row["locale"] != "es-ES" for row in rows)):
            raise InviteError("invalid_mission_scope")
        # A single approved message per unique address, even for dual-platform testers.
        return [Invitation(row["email"], row["locale"], (("mission", selection, ""),))
                for row in sorted(rows, key=lambda row: row["email"])]
    if selection == IOS_GUIDE or roster.get("purpose") == IOS_GUIDE:
        if (selection != IOS_GUIDE or roster.get("purpose") != IOS_GUIDE
                or (environment, platform) != ("pro", "ios") or any(versions.values())
                or channels != {"ios": {"guide_only": True}}
                or any(row["platforms"] != ["ios"] for row in rows)):
            raise InviteError("invalid_guide_scope")
        # Instructions precede Apple enrollment. No build, acceptance link or store API.
        return [Invitation(row["email"], row["locale"], (("ios", IOS_GUIDE, TESTFLIGHT_STORE),))
                for row in sorted(rows, key=lambda row: row["email"])]
    selected_platforms = PLATFORMS if platform == "auto" else (platform,)
    chosen = {
        candidate for candidate in selected_platforms
        if any(candidate in row["platforms"] for row in rows)
    }
    if not chosen or any(version and candidate not in chosen for candidate, version in versions.items()):
        raise InviteError("no_eligible_platform_or_unused_version")
    # A closed test invitation must never silently use the previous internal roster.
    alpha = "android" in chosen and channels["android"].get("track") == "alpha"
    if alpha != (selection == "pro_android_alpha") or (alpha and (environment, platform) != ("pro", "android")):
        raise InviteError("play_alpha_selection_mismatch")
    destinations = {}
    for candidate in PLATFORMS:
        if candidate not in chosen:
            continue
        authorized = [row["email"] for row in rows if candidate in row["platforms"]]
        version, url = resolve(candidate, environment, versions.get(candidate), channels[candidate], authorized)
        if candidate == "android" and alpha and url != PRO_ALPHA_URL:
            raise InviteError("play_alpha_destination_mismatch")
        host = urlsplit(url).netloc
        valid_host = host == "play.google.com" if candidate == "android" else (
            host == "testflight.apple.com" or url == TESTFLIGHT_STORE
        )
        if not valid_host or not url.startswith("https://") or not _VERSION.fullmatch(version):
            raise InviteError("invalid_store_destination")
        destinations[candidate] = (candidate, version, url)
    return [
        Invitation(row["email"], row["locale"], tuple(
            destinations[candidate] for candidate in PLATFORMS
            if candidate in destinations and candidate in row["platforms"]
        ))
        for row in sorted(rows, key=lambda row: row["email"])
        if any(candidate in row["platforms"] for candidate in destinations)
    ]


def _digest(key: bytes, value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    return hmac.digest(key, payload, hashlib.sha256).hex()


def render_invitation(environment: str, invitation: Invitation) -> tuple[str, str]:
    if any(dest[0] == "mission" for dest in invitation.destinations):
        selection = invitation.destinations[0][1]
        if (environment != "pro" or invitation.locale != "es-ES" or selection not in MISSIONS
                or invitation.destinations != (("mission", selection, ""),)):
            raise InviteError("invalid_mission_scope")
        number, title = MISSIONS[selection]
        return (f"Chispa&Hoop · {title}",
                files(__package__).joinpath(f"mission_{number}_es.html").read_text(encoding="utf-8"))
    if invitation.destinations == (("ios", IOS_GUIDE, TESTFLIGHT_STORE),):
        if environment != "pro":
            raise InviteError("invalid_guide_scope")
        return render_email("ios-guide", invitation.locale, store=TESTFLIGHT_STORE)
    es = invitation.locale == "es-ES"
    if (environment == "pro" and len(invitation.destinations) == 1
            and invitation.destinations[0][0] == "android" and invitation.destinations[0][2] == PRO_ALPHA_URL):
        return render_email(
            "android-alpha", invitation.locale, join=PRO_ALPHA_URL,
            install=f"https://play.google.com/store/apps/details?id={PLAY_TARGETS[environment][0]}",
        )
    buttons = []
    notes = []
    for platform, version, url in invitation.destinations:
        if platform == "android":
            package, _ = PLAY_TARGETS[environment]
            join = "Unirme a la prueba" if es else "Join the test"
            install = "Instalar desde Google Play" if es else "Install from Google Play"
            buttons.extend((
                (platform, join, url,
                 "1. Acepta la invitación" if es else "1. Accept the invitation",
                 "Abre este enlace con la cuenta de Google que recibió la invitación. "
                 "Confirma que quieres participar como tester y vuelve a este correo."
                 if es else
                 "Open this link with the Google Account that received the invitation. "
                 "Confirm you want to join as a tester, then return to this email."),
                (platform, install, f"https://play.google.com/store/apps/details?id={package}",
                 f"2. Instala Chispa&Hoop · {version}" if es else f"2. Install Chispa&Hoop · {version}",
                 "Si ya has aceptado, abre este enlace en tu móvil. "
                 "Usa la misma cuenta en Google Play y pulsa Instalar."
                 if es else
                 "Once you’ve accepted, open this link on your phone. "
                 "Use the same account in Google Play and tap Install."),
            ))
        elif url == TESTFLIGHT_STORE:
            buttons.append((platform, f"TestFlight · {version}", url, "", ""))
            name = "Chispa&Hoop Staging" if environment == "staging" else (
                "Chispa&Hoop Entrenador" if es else "Chispa&Hoop Coach"
            )
            notes.append(
                f"Abre TestFlight en tu iPhone, selecciona {name} y pulsa Instalar o Actualizar."
                if es else f"Open TestFlight on your iPhone, select {name} and tap Install or Update."
            )
        else:
            guide = "Guía TestFlight" if es else "TestFlight guide"
            buttons.append((platform, f"{guide} · {version}", url, "", ""))
            notes.append(
                "Para acceder en iOS, acepta primero el correo de invitación de Apple y abre TestFlight."
                if es else "To get access on iOS, first accept Apple's invitation email, then open TestFlight."
            )
    name = "PRO" if environment == "pro" else ("Staging (pruebas)" if es else "Staging (testing)")
    return render_email(
        "mobile-test", invitation.locale, environment=name, buttons=tuple(buttons), note=" ".join(notes),
    )


def approval_code(
    key: bytes, environment: str, plan: list[Invitation], *, campaign: str = "",
    sender: str = "", revision: str = "",
) -> str:
    return _digest(key, [environment, campaign, sender, revision, [
        (invite.address, render_invitation(environment, invite), invite.destinations) for invite in plan
    ]])


def summary(plan: list[Invitation]) -> dict:
    versions = {platform: version for invite in plan for platform, version, _ in invite.destinations}
    counts = Counter("+".join(platform for platform, _, _ in invite.destinations) for invite in plan)
    return {"recipients": len(plan), "counts": dict(counts), "versions": versions}


def deliver(
    environment: str, plan: list[Invitation], *, key: bytes, sender: str,
    send: Callable, ledger, campaign: str = "",
) -> dict:
    counts = Counter({"sent": 0, "already_sent": 0, "pending": 0})
    for invite in plan:
        subject, html = render_invitation(environment, invite)
        release = [(platform, version) for platform, version, _ in invite.destinations]
        scope = ["campaign", campaign] if campaign else ["release", release]
        identity = _digest(key, ["tester-invite-v1", environment, invite.address, scope])
        payload = _digest(key, [sender, subject, html])
        status = ledger.reserve(identity, payload)
        if status != "send":
            counts[status] += 1
            continue
        result = send(invite.address, subject, html, idempotency_key=f"tester-invite/{identity}")
        if result.get("ok") and result.get("id") and not result.get("skipped"):
            ledger.complete(identity)
            counts["sent"] += 1
        else:
            counts["pending"] += 1
    return dict(counts)
