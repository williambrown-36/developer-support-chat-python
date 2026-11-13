from support_chat import LeaveResult, SupportSession, handle_visitor_leave


class FakeClient:
    def __init__(self) -> None:
        self.published = []
        self.emails = []

    def realtime_publish(self, channel, event, data, account_id):
        self.published.append((channel, event, data, account_id))
        return {"ok": True}

    def email_send(self, to, subject, body):
        self.emails.append((to, subject, body))
        return {"ok": True, "data": {"message_id": "msg-test-1"}}


def test_visitor_leave_publishes_and_emails_the_same_transcript():
    client = FakeClient()
    session = SupportSession("visitor-7", "support-7", "acct-1", "Build event: release blocked", "oncall@example.org")

    result = handle_visitor_leave(client, session)

    assert result == LeaveResult(True, "msg-test-1")
    assert client.published[0][1] == "visitor.left"
    assert client.published[0][2]["transcript"] == session.transcript
    assert client.emails == [(session.email, "Developer support transcript", session.transcript)]
