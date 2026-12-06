# Python Realtime Presence Accuracy Expectations for Poll API Denominators with 3 Rules

Choose a realtime presence API approach by what the live poll's denominator means. Accuracy expectations should specify when ghost users disappear after a connection drop. For an ecommerce session, count recently confirmed viewers separately from accepted ballots, and give every viewer connection an explicit expiry. Otherwise, a shopper who drops during a product demonstration can remain in the audience count while the poll keeps accepting responses from everyone else.

TL;DR: Use server-authoritative session membership, fence reconnects with a new generation, and expire membership on reads. Keep ballots in a separate ledger. The 12-second lease below is an illustrative policy to evaluate, not a promise about network failure detection. Presence accuracy means an explicit window of uncertainty; it cannot mean proof that a shopper is still watching.

The denominator matters. A poll asking shoppers to choose the next product color needs a clear answer to whether its percentage means votes per recently confirmed viewer or votes per participating voter. Those are different metrics. A frozen ballot should not disappear because its author loses connectivity.

## What accuracy expectations should a realtime presence API set for poll viewers?

Define three rules before choosing an API: membership belongs to an authenticated viewer within a session; a reconnect supersedes the previous connection generation; accepted ballots survive membership expiry. In this design, a tab is a connection slot and a viewer is the counting unit. Two tabs may renew independently, but they contribute one viewer to the audience. This makes the proposed contract specific enough to test.

Count viewers once.

The data flow is straightforward: an authenticated connection receives a generation from the authority, sends numbered renewals, and receives snapshots calculated against an authority-owned clock. The snapshot filters expired connections and deduplicates their viewer identities. Voting consults membership but writes to a separate ballot ledger, so the result screen can show both accepted ballots and currently confirmed viewers without treating them as interchangeable.

For a Node.js API implementation, the same state transitions can sit behind the connection handlers. The Python example makes the policy executable in a notebook before translating it into the serving stack. It models one poll and one authority; it does not implement authentication, network transport, durable storage, or distributed coordination. Caller-supplied viewer identities and timestamps are test inputs here. Production handlers must derive them from authenticated context and the authority's clock.

## An executable membership contract

This example uses logical seconds to make every boundary reproducible. Save it as a Python file and run it directly. A lease lasts 12 seconds; renewing at time 4 moves its expiry to time 16. Those values are chosen fixtures. No latency measurement is implied.

```python
from dataclasses import dataclass


@dataclass
class Lease:
    generation: int
    sequence: int
    expires_at: float


class Poll:
    def __init__(self, ttl=12):
        self.ttl = ttl
        self.generations = {}
        self.leases = {}
        self.ballots = {}
        self.is_open = True

    def connect(self, viewer, tab, now):
        key = (viewer, tab)
        generation = self.generations.get(key, 0) + 1
        self.generations[key] = generation
        self.leases[key] = Lease(generation, 0, now + self.ttl)
        return generation

    def renew(self, viewer, tab, generation, sequence, now):
        lease = self.leases.get((viewer, tab))
        if lease is None or generation != lease.generation:
            return False
        if now >= lease.expires_at or sequence <= lease.sequence:
            return False
        lease.sequence = sequence
        lease.expires_at = now + self.ttl
        return True

    def audience(self, now):
        return {
            viewer
            for (viewer, _), lease in self.leases.items()
            if now < lease.expires_at
        }

    def vote(self, viewer, choice, now):
        if not self.is_open or viewer not in self.audience(now):
            return False
        if viewer in self.ballots:
            return self.ballots[viewer] == choice
        self.ballots[viewer] = choice
        return True


poll = Poll()
old_generation = poll.connect("shopper_17", "tab_a", 0)
poll.connect("shopper_17", "tab_b", 0)
assert len(poll.audience(0)) == 1
assert poll.vote("shopper_17", "blue", 1)
assert poll.vote("shopper_17", "blue", 2)
assert len(poll.ballots) == 1
new_generation = poll.connect("shopper_17", "tab_a", 3)
assert not poll.renew("shopper_17", "tab_a", old_generation, 1, 4)
assert poll.renew("shopper_17", "tab_a", new_generation, 1, 4)
assert not poll.renew("shopper_17", "tab_a", new_generation, 1, 5)
assert len(poll.audience(15)) == 1
assert len(poll.audience(16)) == 0
assert len(poll.ballots) == 1
print("Membership expired; the accepted ballot remains.")
```

The sharp edge is the equality boundary: at time 16 the renewed lease is already expired. An expired connection cannot renew itself in this model; it must reconnect and receive another generation. A delayed packet from the earlier generation cannot extend the replacement connection, even if its sequence number looks new. The repeated sequence is rejected too, so replaying a renewal does not keep moving the deadline. This is a useful notebook-to-prod checkpoint. The assertions express the intended poll semantics before any transport library enters the picture, and the generation check exposes a failure that an ordinary connect/disconnect demonstration could easily miss. The model also makes its limit visible: an unseen network drop immediately after a successful renewal can leave membership valid for almost the full lease interval.

The accepted ballot has a different lifetime from its author's connection.

## Accuracy includes the snapshot readers actually see

A lease deadline defines authority-side validity. It does not, by itself, define how fresh the host's screen is. If a snapshot is cached, queued, or rendered late, its count can describe an earlier moment. For this design, attach an observation time and a membership revision to snapshots, reject revisions older than the last applied revision, and refresh the snapshot when a client reconnects. Evaluate the display path as well as the lease function. A passing unit test cannot establish the freshness of a remote screen.

Be precise here.

Transport state is another observation, with its own meaning. The WebRTC specification defines peer connection and ICE connection states, including disconnected and failed states. Those states are useful transport evidence, but the specification does not define an ecommerce poll's authenticated audience, ballot eligibility, or tab deduplication policy. Keep that policy in the application contract. A connection-state label alone cannot establish which viewer identity belongs in the denominator. The percentage deserves equal care. Accepted ballots divided by the current audience can exceed 100 percent after voters leave. In the fixture, one ballot remains when the audience becomes zero, so that expression is undefined. Show accepted ballot totals separately, or explicitly define an eligible cohort captured at a particular point in the poll. If the product requires participation as a percentage of that cohort, persist the cohort and its capture rule rather than silently substituting current presence. This is where the ecommerce workflow determines the architecture.

## Evaluate the contract before choosing the transport

An eval-driven selection starts with a trace, not a feature matrix. Replay the example's two tabs, stale generation, duplicate renewal, and exact expiry boundary against each candidate implementation. Extend that trace with a vote concurrent with poll closure, a dropped acknowledgement followed by a retry, and a client reconnecting after it missed several snapshots. Require the authority to serialize the vote-versus-close decision and define the resulting acceptance order.

Measure two different errors: how long an absent viewer remains displayed, and how often an active viewer disappears. Shortening the lease targets the first error but gives delayed renewals less room before expiry. Lengthening it does the reverse. The supplied 12-second fixture provides a boundary to test; choosing a production value requires traces from the intended client and network conditions, plus an acceptable uncertainty window agreed with the poll owner.

Do not let an AI feature redefine this evidence. If an agent summarizes audience activity during the session, feed it a revisioned snapshot containing accepted ballot totals and the audience observation time. Treat that summary as presentation. It should never become the authority for membership or vote eligibility. For prompt-cost-aware operation, summarize the smallest sufficient snapshot at a deliberate cadence instead of placing every renewal into model context. That is a proposed processing policy, not a claimed cost saving.

There is a team trade-off too: a small state machine is easy to review locally, while operating its authority across processes adds coordination work. Candidate APIs should be judged on whether their documented semantics can implement the chosen contract, including recovery and identity scope. An attractive presence demo is insufficient evidence.

## Carry the boundary into deployment

Before rollout, preserve the trace as a regression fixture and run it against the actual serving implementation. Move the notebook's dictionary updates into atomic authority-side operations. Across workers, generation allocation and membership writes must agree on ordering; after a restart, generation values must not collide with values still held by clients. Persist ballots with a uniqueness rule scoped to poll and viewer, and define recovery before accepting traffic. The example's in-memory state provides none of that durability.

Then review clock handling, stale snapshot recovery, and cleanup together. Expiry must affect reads even when physical deletion is delayed; otherwise, a cleanup backlog changes the audience count. Retain enough generation information to reject stale connections, and bound storage with a retention policy that respects the poll lifecycle. Observe renewal rejections, snapshot age, reconnect frequency, and ballot retry outcomes without recording unnecessary shopper data.

Finally, put the denominator definition beside the host's result display and rehearse the zero-viewer case. The release criterion is concrete: expired membership disappears at the documented observation boundary, old connections cannot renew replacements, and accepted ballots remain countable. That gives the live poll an accuracy contract the team can explain and test.

## References

- W3C WebRTC 1.0 specification, including peer connection and ICE connection states: https://www.w3.org/TR/webrtc/
