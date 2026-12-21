# YouTube automatic replies

The FastAPI lifespan starts the scheduler. Keep one backend scheduler process running. Browser sessions and dashboard refreshes are not required. The worker checks for due polls every three seconds. A due poll traverses public threads and all replies, reusing complete inline results. Incomplete reply pages trigger paginated comments.list requests.

## Timing

A single active channel with one page starts at 30 seconds. Six quiet scans increase the interval to 60 seconds and 20 quiet scans to 120 seconds. New eligible activity resets the idle count. The previous scan's actual number of list requests and number of connected channels increase the interval as needed. YOUTUBE_LIST_READS_PER_DAY defaults to 3000. This is an estimated pacing budget, not the Google Cloud project's remaining quota. Uploads, replies, manual reads and verification also consume API capacity.

For a controlled test, set YOUTUBE_TEST_SECONDS in the backend process environment before starting it. Use 600 for ten minutes, maximum 900. Leave it unset for normal operation. YOUTUBE_TEST_INTERVAL_SECONDS defaults to 12, supported range 10 to 15. Larger scans, multiple channels and rate limits slow the burst. Avoid saving a permanent test window in .env. Restarting with the variable still set starts a new window.

## Diagnostics

GET /health/scheduler reports the dispatch and YouTube worker states. youtube_polls shows each polling interval, last completed scan start time, consecutive failures and remaining backoff seconds. The in-memory pacing counters reset on process restart. SQL retains provider event IDs, reply jobs and sync cursors. Review pilot-api.log for YouTube detected, classified, delivery and public sync completed. A scan cannot see a comment until YouTube returns it. Do not infer deletion from an absent item.

A temporary read failure leaves the successful cursor in place. Retries slow down exponentially. Rate limits honor Retry-After and a reported exhausted quota pauses polling for an hour before probing again. An ambiguous write is kept in Review to prevent a second public reply. Check the provider thread before any manual action. Verification retries use GET requests only.

The test event on 21 December 2026 was already answered before the interval change. Matching parent, channel, body and reply ID were confirmed via YouTube and inbox event 46. No replay is required.

## Evidence on 21 December 2026

All times below are IST.

| Step | Time | Evidence |
|---|---|---|
| Public submission | 10:56:14 | YouTube publishedAt on the customer comment |
| Next scan | 10:56:48 | Two customer items. No detection of the new root |
| Detection | 10:57:49 | New public root, message 84 |
| Classification and generation | 10:57:50 | Gemini, Sales, Hinglish, event 46 |
| Publication | 10:57:51 | YouTube timestamp on the channel reply |
| Receipt recorded | 10:57:52 | First send job completed |
| Read-back | 10:57:57 | Parent, author and body matched message 85 |

[Original comment](https://www.youtube.com/watch?v=7o3AACZvXPc&lc=Ugwf8nGgB_JbEDr_wER4AaABAg) and [verified channel reply](https://www.youtube.com/watch?v=7o3AACZvXPc&lc=Ugwf8nGgB_JbEDr_wER4AaABAg.AefEAfkSQDsAefEMW-yM0N)

Total platform timestamp difference was 97 seconds. The logs show where the delay occurred. YouTube provided no reason for the earlier absence. The backend was already sending autonomously. The saved reply was never replayed.

The updated backend completed 16 scans spaced 12 seconds apart from 11:04:37 to 11:07:37. This is the scan cadence, not measured end-to-end latency. Live read-back matched the most recent previously sent Facebook Page comment, Messenger DM, Instagram comment and Instagram DM. No fresh messages were sent to test those platforms.

Regression checks passed for 228 backend tests and 6 frontend tests. Scenarios covered pagination, self exclusion, rate limiting, temporary outages, uncertain writes, numeric diagnostic markers, privacy, contextual follow-ups and language selection.
