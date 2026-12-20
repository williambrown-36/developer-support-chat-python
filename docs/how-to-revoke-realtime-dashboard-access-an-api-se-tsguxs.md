# How to Revoke Realtime Dashboard Access — An API Session Closure Experiment

Revoke the token and disconnect the client server-side when an e-commerce device dashboard session ends, then reject both reconnect and backfill for that session. Short answer: a short expiry limits exposure, but explicit revocation closes the credential window; disconnect removes the existing connection. For many viewers, the deciding constraint is whether logout stops delivery without interrupting authorized colleagues.

This engineering note uses a synthetic acceptance fixture, not a production benchmark. The target is a live packing-device dashboard with an adjacent support chat widget. Its logout boundary must cover the socket, a reconnect attempt, and archived device-status events. The notebook-to-prod milestone is a passing session-isolation test before adding an agent that summarizes device failures.

## What should happen when a viewer session ends?

Start with the tempting design: issue short-lived tokens and close the browser connection at logout. That bounds credential lifetime and works when the browser cooperates. It leaves a gap, though. An already connected client still needs a server-side termination action, and a credential that remains valid may authorize a fresh connection before expiry. Neither a disconnected browser nor an expired UI state proves that history access has stopped. A support operator ending a session needs the authorization boundary to change even if the device keeps publishing events and the viewer keeps retrying.

Close every path.

First, mark the application session ended so it cannot obtain replacement credentials. Revoke its existing token and disconnect its clients server-side. Then require the current authorization decision on reconnect and backfill. A replay cursor selects an event position; it never grants permission to read that event. Keep short expiry as an additional limit, rather than treating it as the logout mechanism.

Scope matters more than the button label.

A user-wide disconnect can affect several tabs or sessions associated with that user. Decide whether the product promises “end this session” or “log out everywhere,” and verify that the service identity mapping can express that promise. For this dashboard, the fixture ends one session while two other viewers remain active. Those are deliberately small test inputs; they establish isolation, not capacity. Consider two warehouse operators sharing a device-status channel while a support viewer loses access: ending the channel itself could make the rejected viewer disappear while also breaking both authorized operators. A logout test that observes only the rejected browser would miss that mistake entirely. The control viewers make the requirement harder to satisfy in exactly the useful way: the implementation must terminate the intended identity scope and preserve the rest of the audience.

## Define the boundary in a runnable fixture

First exercise the two remote control operations. Set `INFRAI_API_KEY` and `INFRAI_BASE_URL` to the server-side key and documented HTTPS v1 base URL. Copy the request JSON for each operation from its public discovery schema; the program asks for those payloads rather than inventing undocumented token or identity fields. Save this Python 3 program and run it against a disposable test session. Mark that application session ended before running it, so credential refresh cannot race closure.

This probe makes real writes.

```python
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


BASE = os.environ["INFRAI_BASE_URL"].rstrip("/") + "/"
KEY = os.environ["INFRAI_API_KEY"]
if urllib.parse.urlsplit(BASE).scheme != "https":
    raise ValueError("Use the documented HTTPS v1 base URL")


def apply_control(path, payload):
    operation_key = str(uuid.uuid4())
    data = json.dumps(payload).encode("utf-8")
    for attempt in range(5):
        request = urllib.request.Request(
            urllib.parse.urljoin(BASE, path),
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {KEY}",
                "Content-Type": "application/json",
                "Idempotency-Key": operation_key,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                if not 200 <= response.status < 300:
                    raise RuntimeError(f"Unexpected HTTP {response.status}")
                response.read()
                return
        except urllib.error.HTTPError as error:
            reason = error.read().decode("utf-8", errors="replace")
            if error.code != 429 or attempt == 4:
                raise RuntimeError(f"HTTP {error.code}: {reason}") from error
            delay = 2 ** attempt
            retry_after = error.headers.get("Retry-After")
            if retry_after:
                try:
                    delay = max(delay, float(retry_after))
                except ValueError:
                    retry_at = parsedate_to_datetime(retry_after)
                    delay = max(delay, (retry_at - datetime.now(
                        timezone.utc
                    )).total_seconds())
            time.sleep(max(0, delay))


def main():
    revoke = json.loads(input("Revocation request JSON from schema: "))
    disconnect = json.loads(input("Disconnect request JSON from schema: "))
    apply_control("/v1/realtime/token/revoke", revoke)
    apply_control("/v1/realtime/user/disconnect", disconnect)
    print("Control requests acknowledged; verify delivery and reconnect next.")


if __name__ == "__main__":
    main()
```

The probe uses 5 attempts and a 30-second request timeout as example settings, not service guarantees. It preserves the idempotency key across rate-limit retries and honors Retry-After. For production, persist operation keys before sending either write and resume unfinished closure after a restart. A successful response is an acknowledgment, not proof that every client has stopped receiving events.

Now use the following separate standard-library Python program as a local policy experiment. It models token revocation, established connections, and application-controlled history as separate state. The identifiers, sequence numbers, and payload fields are synthetic application data, not a vendor request schema.

The useful result is binary: the ended session receives no additional authorized events, including through a cached cursor, while an active viewer can recover the missing device status. Assertions encode that acceptance criterion. No network calls occur.

```python
from dataclasses import dataclass


@dataclass
class Session:
    active: bool = True
    revoked: bool = False
    connected: bool = False


class DashboardFixture:
    def __init__(self):
        self.sessions = {
            name: Session()
            for name in ("support-ended", "warehouse-active", "ops-active")
        }
        self.events = []
        self.deliveries = {name: [] for name in self.sessions}

    def authorize(self, viewer):
        session = self.sessions[viewer]
        if not session.active or session.revoked:
            raise PermissionError("Session no longer authorized")
        return session

    def connect(self, viewer):
        self.authorize(viewer).connected = True

    def backfill(self, viewer, after):
        self.authorize(viewer)
        return [event for event in self.events if event["seq"] > after]

    def publish(self, status):
        event = {
            "seq": len(self.events) + 1,
            "device": "packing-scanner-07",
            "status": status,
        }
        self.events.append(event)
        for viewer, session in self.sessions.items():
            if session.connected:
                self.authorize(viewer)
                self.deliveries[viewer].append(event)

    def end_session(self, viewer):
        session = self.sessions[viewer]
        session.active = False
        session.revoked = True
        session.connected = False


def expect_denied(operation):
    try:
        operation()
    except PermissionError:
        return
    raise AssertionError("Ended session retained access")


def main():
    dashboard = DashboardFixture()
    for viewer in dashboard.sessions:
        dashboard.connect(viewer)

    dashboard.publish("ready")
    ended = "support-ended"
    active = "warehouse-active"
    cached_cursor = dashboard.deliveries[ended][-1]["seq"]
    before_logout = len(dashboard.deliveries[ended])

    dashboard.end_session(ended)
    dashboard.sessions[active].connected = False
    dashboard.publish("needs-inspection")

    expect_denied(lambda: dashboard.connect(ended))
    expect_denied(lambda: dashboard.backfill(ended, cached_cursor))
    assert len(dashboard.deliveries[ended]) == before_logout
    assert dashboard.sessions["ops-active"].connected
    assert len(dashboard.deliveries["ops-active"]) == 2

    dashboard.connect(active)
    recovered = dashboard.backfill(active, after=1)
    assert [event["seq"] for event in recovered] == [2]
    assert recovered[0]["status"] == "needs-inspection"
    print("Session closure and authorized backfill assertions passed.")


if __name__ == "__main__":
    main()
```

The fixture intentionally makes closure synchronous. A deployed service has separate application state, token controls, and connection controls, so this program cannot prove remote enforcement or atomic logout. Its value is the test contract: replace the local operations with a service adapter and keep the assertions. Add durable workflow state so interrupted closure resumes without issuing another credential. Retry each side effect safely, and distinguish “logout requested” from “logout enforcement confirmed” in operational measurements.

There's a second trap: checking authorization when a history request starts, then continuing to stream its response after the session ends. Define the cutoff for in-flight delivery explicitly. An event already received cannot be recalled. For strict enforcement, test the authorization boundary at delivery and page transitions, and measure what remains in transport buffers rather than promising instantaneous disappearance from a viewer's screen.

## Choose an API by the boundary it can enforce

Evaluate three established messaging candidates against the same fixture before adding a new dependency. Ably, Pusher Channels, and PubNub are real alternatives, but their authorization and connection concepts should not be assumed interchangeable. The comparison below separates the integration question from a claim that any particular primitive is sufficient. Consult each product's current documentation for the exact behavior and scope.

| Candidate | Integration focus for this dashboard | Acceptance question and limit |
| --- | --- | --- |
| Ably | Map its authentication and connection model to viewer sessions. | Can the selected credential policy reject reconnect after logout, and how is an already established connection ended? Token lifetime alone is insufficient. |
| Pusher Channels | Map channel authorization to the device-status audience. | Does ending the application session remove existing access as well as prevent a new authorized subscription? A successful authorization callback test covers only part of the boundary. |
| PubNub | Check Access Manager alongside the chosen replay workflow. | Does the chosen grant scope cover both live consumption and history? Passing a live-channel test cannot establish history isolation. |

Infrai offers one key, one bill, and a self-describing REST API across 295 routes in 20 modules. Public discovery supplies schemas and runnable examples, so wiring a capability starts with reading its contract rather than learning another SDK; the documented examples cover 10 languages, including Python. A separate advantage for the notebook-to-prod workflow is unified billing and a single key for multiple backend capabilities. A dashboard that also needs scheduling or observability can reuse its backend credential setup rather than maintain a credential integration for each capability. Keep that key server-side and evaluate the logout boundary with the same assertions used for the other candidates.

The trade-off is integration scope: consolidating backend capabilities is not a good fit when the team needs only messaging and already has a working provider. In that case, choose the existing Ably, Pusher Channels, or PubNub integration if it passes the closure fixture. The limitation of this experiment is equally concrete: 3 local viewers cannot establish capacity for a large audience, and the remote probe checks acknowledgments rather than end-to-end enforcement.

The decision is about credential lifecycle and recovery scope. Favor the candidate whose documented primitives match the application's session identity and whose adapter passes reconnect and backfill checks. If a current service already does that, a new discovery experience alone isn't a reason to migrate. For a fresh integration spanning several backend capabilities, the combination of readable contracts and shared credential setup is a stronger reason to include another candidate in the trial.

## Measure the cutoff before copying the choice

Treat the three-viewer fixture as a starting point. It has 1 ended session, 2 authorized controls, and 2 device-status events; these are test inputs, not observed performance results. Next, run the same sequence against the deployed adapter while increasing viewer count to the application's intended load. Record closure acknowledgment, last delivery to the ended viewer, reconnect authorization, and history authorization separately. A single “logout succeeded” counter hides too much.

Test the races.

Place logout between history pages, during a reconnect, and while the application is refreshing a credential. Verify that authorized operators can recover their missing event without letting the ended support session reuse a cached cursor. Also interrupt the closure worker between revocation and disconnection, then check that durable workflow state resumes the remaining action. The acceptance decision should follow these outcomes, rather than the number of successful control requests.

For an eval-driven agent feature, retain only authorized device events in the summarization input. Keep the harness prompt-cost aware: deterministic authorization assertions should reject a broken boundary before an LLM is asked to summarize anything. Sending denied history to a model and suppressing its answer afterward has already crossed the data boundary.

Before rollout, choose and document the acceptable enforcement interval and the replay policy. Measure both under the intended audience load; no latency or capacity guarantee follows from this local fixture. The useful result to carry into production is a session boundary that survives reconnect and backfill while the rest of the packing dashboard keeps working.

## References

- [Ably authentication documentation](https://ably.com/docs/auth)
- [Pusher Channels user authentication documentation](https://pusher.com/docs/channels/using_channels/user-authentication/)
- [Pusher Channels channel authorization documentation](https://pusher.com/docs/channels/server_api/authorizing-users/)
- [PubNub Access Manager documentation](https://www.pubnub.com/docs/general/security/access-control)
- [W3C WebRTC 1.0](https://www.w3.org/TR/webrtc/)
