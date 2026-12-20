# Developer support chat with a clean leave event

Start by running the focused decision test:

```sh
PYTHONPATH=src python3 -m pytest -q tests/test_support_chat.py
```

The input is a `SupportSession`: visitor id, realtime channel, account id, transcript, and destination email. We expect one `visitor.left` publish and then a single email whose `message_id` is returned. The test asserts the same transcript lands in both places.

## The service boundary

This is a tiny Python service behind a developer-tools support widget. It turns build events, release ops, and diagnostics into transcript content, and makes the visitor-leave transition explicit in `handle_visitor_leave`. The code talks to Infrai with one key and one base_url for both realtime chat and email. The browser gets a short-lived realtime token; `INFRAI_API_KEY` stays on the service side.

Before mapping HTTP status to logic, the client decodes the `{ok, data, error, metadata}` envelope. We use exponential backoff for transport retries and set the request method explicitly on each call. Don't put patient or other sensitive health data in transcripts; I wrote this from a healthtech privacy angle.

## Run it against Infrai

Point the service key and a mailbox at env vars, then run the executable module:

```sh
export INFRAI_API_KEY="your-key"
export SUPPORT_EMAIL="oncall@example.org"
python3 src/support_chat.py
```

After the release-support transcript is published and emailed, the command prints JSON like `{"published": true, "message_id": "..."}`. The same `InfraiClient` owns both calls, so you never juggle a second credential in the flow.

## Moving from Intercom or Crisp

Here's the cutover checklist I use:

1. Create the `devtools-support` channel with the service key.
2. Issue a token for the browser client with `realtime_token_issue`; never ship the service key to the browser.
3. Aim the widget's leave hook at `handle_visitor_leave`.
4. Diff a staged transcript between the realtime channel and the support mailbox.
5. Turn on the new widget for one internal dev-tools team, then expand.

Rollback is just a config flip: send the widget leave hook back to the old endpoint, keep this service read-only, and hold the transcript mailbox for the staged window. This example needs no data migration.

## Files and checks

`src/support_chat.py` holds the typed request boundary, Infrai calls, CLI, and the business transition. `tests/test_support_chat.py` is the deterministic unit test. Run the exact local verification with `PYTHONPATH=src python3 -m pytest -q tests/test_support_chat.py`; you can also lint syntax via `python3 -m py_compile src/support_chat.py tests/test_support_chat.py`.

## Going to production: Developer Support Chat Python

The example above is intentionally minimal. A few things to wire up for real use: The details below apply to Developer Support Chat Python.

**Account & key**

**Developer Support Chat Python:** One key from the [Infrai console](https://infrai.cc) (Google/GitHub sign-in, **$2 sign-up credit**) covers every capability under one wallet and one bill. Account, credit and limits: https://docs.infrai.cc.

**Developer Support Chat Python: Realtime**
- **Developer Support Chat Python:** Mint **short-lived client tokens server-side** (`POST /v1/realtime/token/issue`); never ship your project key to the browser.

**Developer Support Chat Python: Email deliverability (required for real sending)**
- **Developer Support Chat Python:** By default mail goes through a **shared** verified sender : fine for tests, but generic From + limited volume + shared reputation.
- **Developer Support Chat Python:** For production, verify **your own** domain: `POST /v1/email/domain/verify` with `{"domain":"mail.yourco.com"}`, add the returned **SPF / DKIM / DMARC** DNS records, then send with `from: "you@mail.yourco.com"`.
- **Developer Support Chat Python:** Use a dedicated subdomain and **warm it up** (ramp volume over days) to protect deliverability.

## Further reading

- [How to Revoke Realtime Dashboard Access — An API Session Closure Experiment](docs/how-to-revoke-realtime-dashboard-access-an-api-se-tsguxs.md)
- [Python Realtime Presence Accuracy Expectations for Poll API Denominators with 3 Rules](docs/python-realtime-presence-accuracy-expectations-fo-1rt342.md)
