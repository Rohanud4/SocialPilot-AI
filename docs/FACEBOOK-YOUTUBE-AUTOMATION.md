# Facebook and YouTube rollout · 19 December 2026

At 11:07:16 AM IST, the first eligible customer event was armed independently for Facebook comments, Facebook Messenger and YouTube comments. No SP code is needed. The next eligible event on each channel can cause a real provider write. Activation for subsequent replies requires a separate provider readback of the reply ID, author, body and original comment or recipient. Until then the switch can show OFF. Pause a channel with Cancel test before its first event, or turn its individual switch off after verification.

## Evidence before the deferred customer test

| Channel | Cause and changes | Live read results |
| --- | --- | --- |
| YouTube | The designated tester's thread #1 was Human. It is now AI and Open. The previous blocked message stays in history. The worker checks new top-level comments about every two minutes with overlapping reads and event deduplication. | YouTube channels.list returned HTTP 200 for the connected channel. The stored grant includes youtube.force-ssl. |
| Facebook comments | The backfill previously archived fresh comments. The new Page reader routes eligible events through Gemini and the reply queue. The active path checks post ownership and comment capabilities before dispatch. | Page and comment requests returned HTTP 200. Two comments omitted author data. A GET-only check on the latest historical comment confirmed the Page, parent and reply capability. |
| Messenger | The webhook callback was unreachable and the channel was waiting for a code. A separate Page conversations reader checks the sender, recipient, timestamps and existing event IDs. | HTTP 200 for the conversations edge. One older inbound message had a sender name. The direct profile lookup returned HTTP 400, code 100. No historical send was attempted. |

The Page token passed validation and matched the Page. The app and Page reported feed, messages and messaging_postbacks subscriptions. Graph access included pages_messaging, pages_read_engagement, pages_read_user_content and pages_manage_engagement. App mode and Advanced Access for non-role customers remain unconfirmed. The disconnected public callback is unchanged. Facebook checks recent posts and chats every minute while the backend is online. Polling is bounded to recent results and the preceding hour. Bursts, older posts, provider limits or downtime can cause gaps. The older comment sync also checks nested replies. Unknown authors receive separate local labels. A label does not establish identity across messages.

## Checking the next customer event

1. Use a separate customer account for a new top-level Facebook comment, a Messenger text and a top-level YouTube comment. Existing conversations under human control remain excluded.
2. Open Unified Inbox. Match the event number on the original message and the response. Review the status and any block reason. Sent means a provider ID was returned. Delivery Verified means the reply was found through a separate API read. Neither proves that a person read the message.
3. Check the actual post or recipient chat. An uncertain delivery should be reconciled before a retry. Do not resend historical drafts.

The backend passed 137 tests, the frontend passed three tests and the production build succeeded. No new Facebook or YouTube provider reply ID was available at handoff. Instagram's existing verified channels remained enabled with their original verification event IDs. Automatic moderation and WhatsApp delivery remained disabled.
