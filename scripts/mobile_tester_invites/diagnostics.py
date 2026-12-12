"""Convert integration errors to fixed diagnostic fields before logging."""

from contextlib import contextmanager

import httpx
import requests
from google.api_core.exceptions import GoogleAPICallError
from google.auth.exceptions import GoogleAuthError


class InviteError(ValueError):
    """Domain error whose reason is a fixed code supplied by the workflow code."""

    def __init__(self, reason: str, *, http_status: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.http_status = http_status


class PhaseFailure(InviteError):
    def __init__(self, phase: str, reason: str, *, http_status: int | None = None):
        super().__init__(reason, http_status=http_status)
        self.phase = phase

    def fields(self) -> dict:
        fields = {"phase": self.phase, "reason": self.reason}
        if isinstance(self.http_status, int) and 300 <= self.http_status <= 599:
            fields["http_status"] = int(self.http_status)
        return fields


def failure_for(phase: str, error: Exception) -> PhaseFailure:
    if isinstance(error, PhaseFailure):
        return error
    if isinstance(error, InviteError):
        return PhaseFailure(phase, error.reason, http_status=error.http_status)
    if isinstance(error, GoogleAuthError):
        # AuthorizedSession and the storage client may refresh credentials lazily.
        return PhaseFailure("wif", "google_credentials_failed")
    if isinstance(error, (httpx.HTTPStatusError, requests.HTTPError)) and error.response is not None:
        return PhaseFailure(phase, "http_error", http_status=error.response.status_code)
    if isinstance(error, GoogleAPICallError):
        return PhaseFailure(phase, "http_error", http_status=error.code)
    if isinstance(error, (httpx.RequestError, requests.RequestException)):
        return PhaseFailure(phase, "transport_error")
    if isinstance(error, (ValueError, KeyError, TypeError)):
        return PhaseFailure(phase, "invalid_configuration_or_response")
    return PhaseFailure(phase, "operation_failed")


@contextmanager
def report_phase(phase: str):
    try:
        yield
    except PhaseFailure:
        raise
    except Exception as error:
        raise failure_for(phase, error) from None
