# Autonomous replies · 18 December 2026

## Current Instagram operation

At 4:41 PM IST the administrator switched both Instagram channels to **Start with next customer**. Each channel can send its first eligible reply without an SP code. The first public reply goes beneath the comment. The first private reply goes to the sender's conversation. Separate provider readback enables subsequent replies for each channel. Until that check succeeds, additional messages on the same channel can stay in Draft. No past draft is replayed. The first-customer mode remains available until verified or cancelled. The 24-hour limit below applies only to coded diagnostic tests.

The configured Cloudflare quick tunnel disconnected. Meta settings were left unchanged. The backend checks Instagram directly every minute while online. This fallback covers the latest 10 media items with up to 25 comments each and 10 conversations with up to 10 messages each, limited to fresh events within the past hour and after activation. High volume or older posts can exceed this coverage. Restoring webhook delivery requires a working public callback. Facebook and YouTube remain in their earlier test modes.

## Rollout

At 3:30 PM IST, all five channels were awaiting their first automated live test. The backend was in live mode with the scheduler running. All five pending tests persisted across a restart. The YouTube polling cursor advanced again after restart. The regression suite passed 123 backend tests and three frontend tests, and the production frontend build succeeded. These checks establish software readiness only.

| Channel | Incoming event | Required evidence before activation |
| --- | --- | --- |
| Instagram comments | Signed Meta webhook | Matching business reply under the original comment |
| Instagram DMs | Signed Meta webhook | Matching outbound message in the sender's conversation |
| Facebook comments | Signed Meta webhook | Matching Page reply under the original comment |
| Messenger | Signed Meta webhook | Matching Page message in the sender's conversation |
| YouTube comments | YouTube polling | Matching channel reply with the correct parent comment |

## Running a test

1. Open **AI Agent Configuration → Automatic replies**. Check the master switch, connection status and expiry. Use the existing test phrase if one is active. **Prepare live test** creates a single-use phrase valid for 24 hours.
2. From a customer account, include the designated SP code exactly once on the indicated channel. Letter case and surrounding punctuation are ignored. A code alone uses the suggested question for analysis. Use a top-level comment for YouTube. Check that the thread is open and under AI control. Keep real operator conversations under human control.
3. In **Unified Inbox**, inspect the incoming event, language, intent, draft, outgoing status and timestamp. Use **Recent automation activity** for the event trail. Gemini analyzes masked text and previous intents. The application selects reviewed multilingual wording and records any rules fallback.
4. **Sent** requires a provider ID. **Delivery Verified** requires a separate API read matching the reply ID, text, business author and parent or recipient. This confirms the provider record. Check the customer view separately to confirm visibility. The application cannot prove the customer read it.
5. A verified test enables only its own channel for eligible new events if the test remains active. The dashboard can be closed. Keep the backend, database, public Meta callback and internet connection available. YouTube normally polls every 15 minutes by default and every minute during a pending test.

## Troubleshooting and stopping

- If no event arrives, check the public HTTPS tunnel, Meta delivery log and webhook signature failures, or the YouTube poll timestamp and quota. Historical Meta imports never initiate replies.
- For new blocked drafts, check the reason beside the inbox message and the automation activity log. Ordinary Facebook automation skips unidentified senders. A coded Facebook trial still requires Page and target checks.
- For a definitive failure, correct the provider issue and use **Retry** only while eligible. If a channel is paused or the event has expired, use a new test or review manually. A worker interruption or uncertain provider write requires reconciliation before another send.
- If provider acceptance is recorded but verification fails, check the original conversation or comment. Verification retries only read provider data. Do not send the same reply again.
- Pause a thread or use **Take over** in Unified Inbox. Use **Resume AI** for that thread when ready. Turning off the master switch cancels pending tests. Already submitted provider requests cannot be recalled.
- Automatic moderation, deletion and WhatsApp delivery remain disabled. Publishing and scheduling are separate controls.

## Instagram incident · 18 December 2026

Signed webhook receipts 18 and 19 (Reel) and 21 (DM) returned HTTP 200. Gemini processed the messages in an open AI conversation. The initial whole-message comparison rejected a different letter case and punctuation before any send job was created. No provider write occurred. The original drafts were left untouched.

The updated live API started at approximately 3:49 PM IST. All 132 backend tests passed. The shared matcher now accepts a single case-insensitive channel code, and verified channels accept ordinary messages without a code. Replayed codes, prior drafts and unverified channels remain gated. Two unrelated SQLite lock errors occurred during YouTube cursor updates. Polling now closes the network read snapshot before advancing the cursor and processing events together.

As of 4:09 PM IST, signed Instagram receipts 24 and 26 produced new drafts with a missing-test-code explanation. Receipt 25 was ignored as a business comment. No new test code had reached the updated worker. Provider delivery remains unverified. See the dashboard for later results.
