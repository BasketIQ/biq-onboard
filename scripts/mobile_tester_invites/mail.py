"""Workflow-local Resend transport ported from the App transactional mailer."""

from __future__ import annotations

from base64 import b64encode
from importlib.resources import files
import logging

import httpx

from .mail_copy import BRAND_IMAGE_ID, BRAND_IMAGE_SRC

logger = logging.getLogger(__name__)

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
        return {"ok": True, "id": data.get("id", "")}
    except Exception:
        logger.warning("Resend send failed")
        return {"ok": False}
