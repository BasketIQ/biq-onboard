"""Workflow-local Resend transport ported from the App transactional mailer."""

from __future__ import annotations

from base64 import b64encode
from importlib.resources import files

import httpx

from .diagnostics import PhaseFailure, failure_for
from .mail_copy import BRAND_IMAGE_ID, BRAND_IMAGE_SRC

_API_URL = "https://api.resend.com/emails"


def send(to: str, subject: str, html: str, *, sender: str, idempotency_key: str, api_key: str) -> dict:
    """Send via Resend without logging recipients, links or provider responses."""
    try:
        payload = {"from": sender, "to": to, "subject": subject, "html": html}
        # Previously prepared mail can be replayed with the same provider payload.
        if BRAND_IMAGE_SRC in html:
            filename = f"{BRAND_IMAGE_ID}.png"
            payload["attachments"] = [{
                "filename": filename,
                "content_id": BRAND_IMAGE_ID,
                "content_type": "image/png",
                "content": b64encode(files(__package__).joinpath(filename).read_bytes()).decode("ascii"),
            }]
        resp = httpx.post(
            _API_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Idempotency-Key": idempotency_key,
            },
            json=payload,
            timeout=10.0,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data.get("id"), str) or not data["id"]:
            raise PhaseFailure("provider", "missing_delivery_receipt")
        return {"ok": True, "id": data["id"]}
    except Exception as error:
        return {"ok": False, "failure": failure_for("provider", error)}
