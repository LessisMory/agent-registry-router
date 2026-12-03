import json
import os

import requests

from adapters.base import BaseAdapter


TOKEN_ENV_VAR = "SETTLEMENT_TRIAGE_TOKEN"
AGENT_ID = "settlement-exception-triage"
SCHEMA_VERSION = "1"
MAX_QUERY_LENGTH = 2000
MAX_RESPONSE_BYTES = 262_144
CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 55  # below the shared ALB's 60-second idle timeout


class SettlementAgentError(RuntimeError):
    """A failed call. Holds only a status and a code, never a token or a raw body."""

    def __init__(self, code, http_status=None, message=None):
        self.code = code
        self.http_status = http_status
        status = "no HTTP response" if http_status is None else f"HTTP {http_status}"
        super().__init__(f"{code} ({status})" + (f": {message}" if message else ""))


class SettlementHttpJsonV1Adapter(BaseAdapter):
    name = "settlement-http-json-v1"
    """Invoke the EC2 settlement triage agent. Each call sends at most one POST."""

    def invoke(self, record, query, caller_role=None):
        # caller_role is not sent: the agent rejects extra fields and maps the
        # token to its simulated group. The router has already checked the role.
        token = os.environ.get(TOKEN_ENV_VAR, "").strip()
        if not token:
            raise SettlementAgentError("TOKEN_NOT_CONFIGURED", message=f"{TOKEN_ENV_VAR} is not set")
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_LENGTH:
            raise SettlementAgentError("INVALID_QUERY", message=f"query must be 1-{MAX_QUERY_LENGTH} characters")

        endpoint = record["binding"]["endpoint"]
        if not endpoint.startswith("https://"):
            raise SettlementAgentError("INVALID_ENDPOINT", message="endpoint must use https")

        try:
            # A plain requests.post does not retry. Redirects are refused so the
            # token is never forwarded to another location.
            with requests.post(
                endpoint,
                json={"query": query},
                headers={"Authorization": f"Bearer {token}"},
                timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS),
                allow_redirects=False,
                stream=True,
            ) as response:
                status = response.status_code
                raw = _read_bounded(response)
        except requests.exceptions.ConnectTimeout:
            # Nothing was delivered. The source IP may not be on the ALB allowlist.
            raise SettlementAgentError("CONNECT_TIMEOUT") from None
        except requests.exceptions.Timeout:
            # The agent may still be running and billing for the model. Do not resend.
            raise SettlementAgentError("READ_TIMEOUT") from None
        except requests.exceptions.RequestException:
            raise SettlementAgentError("CONNECTION_FAILED") from None

        if token.encode("utf-8") in raw:
            raise SettlementAgentError("RESPONSE_WITHHELD", status, "response contained the credential")

        body = _parse_json(raw)
        if status != 200:
            code, message = _error_details(body)
            raise SettlementAgentError(code, status, message)
        if (
            not isinstance(body, dict)
            or body.get("schema_version") != SCHEMA_VERSION
            or body.get("agent_id") != AGENT_ID
            or body.get("status") != "ok"
            or not isinstance(body.get("answer"), str)
            or not body["answer"].strip()
        ):
            raise SettlementAgentError("UNEXPECTED_RESPONSE", status)
        return body["answer"]


def _read_bounded(response):
    raw = b""
    for chunk in response.iter_content(chunk_size=8192):
        raw += chunk
        if len(raw) > MAX_RESPONSE_BYTES:
            raise SettlementAgentError("RESPONSE_TOO_LARGE", response.status_code)
    return raw


def _parse_json(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None  # for example an ALB 502/503/504 HTML page


def _error_details(body):
    """Return (code, safe message) for every known error format."""
    if not isinstance(body, dict):
        return "NON_JSON_ERROR", None
    # Python agent: {"status": "denied", "error_code": "...", "message": "..."}
    if isinstance(body.get("error_code"), str):
        message = body.get("message")
        return body["error_code"], message if isinstance(message, str) else None
    error = body.get("error")
    # nginx: {"status": "error", "error": {"code": "SERVICE_BUSY"}}
    if isinstance(error, dict) and isinstance(error.get("code"), str):
        return error["code"], None
    # ALB fixed response: {"error": "NOT_FOUND"}
    if isinstance(error, str):
        return error, None
    return "UNKNOWN_ERROR", None
