# YouTube comment investigation
19 December 2026 · All times IST

## Finding

The phone-number tests were absent from both the channel API results and the local database. No evidence connects their removal to SocialPilot. YouTube filtering is plausible. No removal reason or test comment ID was available, so the cause of disappearance remains unconfirmed. A comment can disappear between the worker's two-minute polls. No live phone number was posted for this investigation.

## Channel evidence

Around 16:57, authenticated commentThreads.list reads returned HTTP 200 for published (3 threads), heldForReview (0) and likelySpam (0). The two public videos reported 2 and 4 comments. Per-video checks found one and two roots respectively. Each comments.list parent lookup returned one channel reply and zero customer follow-ups. None contained a phone number. These are results at read time, not a complete history of submissions.

Direct ID lookups returned local message pairs 52/53, 70/71 and 72/73. Older local customer messages 1 and 50 and channel reply 4 returned empty HTTP 200 results. None of those older messages contained a phone number. They remain stored locally. The newest inquiry arrived at 16:55:47 and its channel response at 16:57:15 was readable through YouTube. This confirms that exchange alone. There was no live nested customer reply available for end-to-end verification.

## Application evidence

- Reviewed 25 backend logs, stored events, moderation audits and jobs. The only recorded YouTube moderation writes found were a previously authorized manual hold and restore on local comment 1 on December 18, at 11:21:25 and 11:21:30. Both succeeded with HTTP 204. Local approval at 11:21:28 was a dashboard decision. No YouTube delete or rejection was found. Older engagement logs lacked complete request-level detail.
- Two earlier poll connection failures occurred around 11:51 and 11:52 on December 19. No evidence ties those failures to these tests.
- Nine stored YouTube messages contained no detected phone number. There were no YouTube leads or stored YouTube customer phone numbers.
- Automatic moderation, auto-hide and WhatsApp delivery were off. No moderation jobs were queued or running. Authorized manual moderation remains available.

## Fixes

- agents/workflow.py, agents/page_replies.py, services/security.py and services/collection.py under backend/app now handle public YouTube phone numbers separately. Previously, phone detection could block the AI response locally. It did not send a removal request. Eligible comments now get a localized invitation to Instagram DM. If the destination is unavailable the item stays in local review. The detector intentionally treats long digit strings conservatively, including some order references.
- Public numbers are excluded from lead qualification even with prior consent. Phone turns bypass external AI inference and are redacted in conversation context. Existing inquiries remain available. routes/api.py and integrations/social.py guard manual and queued public replies against repeating numbers.
- integrations/social.py and workers/jobs.py check source availability before delivery. A missing source stops that item without disabling other replies. The YouTube delete call was removed. Only explicitly authorized manual hold and restore actions can reach the moderation endpoint.
- integrations/sync.py and workers/jobs.py record read results and public synchronization counts without logging comment bodies. Missing comments remain in history. Thread and author identifiers separate individual customers. Pagination, channel self-reply exclusion and duplicate protection are covered by regression tests.

## Verification and next evidence

201 backend tests passed, including 15 isolated privacy cases in backend/tests/test_youtube_privacy.py. Six frontend scheduling and directory tests passed. The backend restarted in live mode with the scheduler running. The frontend returned HTTP 200. At 17:03:54 the restarted worker logged HTTP 200 for one thread scan and three reply scans, with 3 customer items, 0 customer follow-ups and 0 possible phone items. No live publication, replay or destructive test was performed.

Review YouTube Studio's Held queue, blocked words and hidden users. [YouTube moderation settings](https://support.google.com/youtube/answer/9483359?hl=en) describe automated filtering. Empty results cannot establish a blanket phone-number policy. If another incident occurs, retain the comment link or ID and timestamp without copying the number. Compare it with [comments.list](https://developers.google.com/youtube/v3/docs/comments/list) and the next worker poll. Use Instagram DM for contact details.
