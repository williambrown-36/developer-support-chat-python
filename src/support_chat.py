"""Developer support chat workflow with privacy-aware transcript handling."""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class InfraiError(RuntimeError):
    def __init__(self, code: str, detail: Any, status: int) -> None:
        super().__init__(f"Infrai request rejected: {code}")
        self.code = code
        self.detail = detail
        self.status = status


class InfraiClient:
    def __init__(self, key: str, base_url: str = "https://api.infrai.cc/v1") -> None:
        self.key = key
        self.base_url = base_url.rstrip("/")

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        encoded = json.dumps(body).encode() if body is not None else None
        request = Request(
            f"{self.base_url}{path}",
            data=encoded,
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
            method=method,
        )
        for attempt in range(4):
            try:
                with urlopen(request, timeout=15) as response:
                    status = response.status
                    envelope = json.loads(response.read().decode())
            except HTTPError as error:
                status = error.code
                try:
                    envelope = json.loads(error.read().decode())
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise InfraiError("HTTP_ERROR", {}, status) from error
            except URLError as error:
                if attempt == 3:
                    raise RuntimeError("Infrai transport failed") from error
                time.sleep(2**attempt)
                continue

            if not envelope.get("ok"):
                detail = envelope.get("error", {})
                raise InfraiError(detail.get("code", "REQUEST_REJECTED"), detail, status)
            if status == 429 and attempt < 3:
                time.sleep(2**attempt)
                continue
            if status >= 500:
                raise InfraiError("SERVER_RESPONSE", envelope.get("error", {}), status)
            return envelope
        raise RuntimeError("Infrai request retry budget exhausted")

    def realtime_token_issue(self, client_id: str, channels: list[str]) -> dict[str, Any]:
        return self._request(
            "POST",
            "/realtime/token/issue",
            {"client_id": client_id, "channels": channels, "capabilities": ["publish", "subscribe"], "ttl_seconds": 3600},
        )

    def realtime_publish(self, channel: str, event: str, data: dict[str, Any], account_id: str) -> dict[str, Any]:
        return self._request("POST", "/realtime/publish", {"channel": channel, "event": event, "data": data, "account_id": account_id})

    def email_send(self, to: str, subject: str, body: str) -> dict[str, Any]:
        return self._request("POST", "/email/send", {"to": to, "subject": subject, "body": body})


@dataclass(frozen=True)
class SupportSession:
    visitor_id: str
    channel: str
    account_id: str
    transcript: str
    email: str


@dataclass(frozen=True)
class LeaveResult:
    published: bool
    message_id: str


def handle_visitor_leave(client: InfraiClient, session: SupportSession) -> LeaveResult:
    """Publish the audit event and email only the transcript needed by support."""
    client.realtime_publish(
        session.channel,
        "visitor.left",
        {"visitor_id": session.visitor_id, "transcript": session.transcript},
        session.account_id,
    )
    response = client.email_send(session.email, "Developer support transcript", session.transcript)
    return LeaveResult(published=True, message_id=response["data"]["message_id"])


def main() -> int:
    key = os.environ.get("INFRAI_API_KEY")
    if not key:
        print("Set INFRAI_API_KEY before running this example.", file=sys.stderr)
        return 2
    session = SupportSession(
        visitor_id=os.environ.get("SUPPORT_VISITOR_ID", str(uuid.uuid4())),
        channel=os.environ.get("SUPPORT_CHANNEL", "devtools-support"),
        account_id=os.environ.get("SUPPORT_ACCOUNT_ID", "developer-tools"),
        transcript="Release 2026.10 is waiting on a signed build artifact.",
        email=os.environ.get("SUPPORT_EMAIL", "support@example.org"),
    )
    client = InfraiClient(key)
    result = handle_visitor_leave(client, session)
    print(json.dumps({"published": result.published, "message_id": result.message_id}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
