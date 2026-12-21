# API reference

[Interactive schema](http://localhost:8000/docs) · [OpenAPI export](openapi.json)

In Postman select Import, choose openapi.json, and use http://localhost:8000 as the base URL. Keep cookies enabled. Login returns an HTTP-only session cookie. The dashboard uses the same paths under /api through Next. The browser should use localhost consistently. A second login replaces the first session. Empty credentials work only in local demo with no admin password.

| Method and path | Use |
| --- | --- |
| POST /auth/login, GET /auth/me, POST /auth/logout | Login with name and password, inspect session and invalidate |
| GET /workspace, GET /records/{collection} | Dashboard or one of accounts, comments, posts, customers, threads, leads, departments, notifications, products, activity. Use limit 1–500 and offset. The individual collection endpoint filters q within the page |
| POST /accounts/connect, GET /oauth/callback, POST /accounts/{id} | Connect by platform, OAuth redirect, Test, Refresh, Sync Posts, Sync Comments, Subscribe, Disconnect or Reconnect |
| POST /products, POST /media, GET /media/{id} | Product with action Create and text, upload multipart file and retrieve authorized media |
| POST /posts, POST /posts/{id} | Create immediately or set due. Cancel or Retry a publication ID. A stable request key prevents resubmission. Use additional for up to nine more Instagram media IDs, tags for YouTube tags, visibility for private, unlisted or public |
| GET /customers/{id}, GET and POST /threads/{id} | History, Take over, Pause, Resume, Close, Open, Read, Contact, Reply and Assign |
| POST /comments/{id} | Reply with text, Approve, Reject, Hide, Delete or Restore |
| GET and POST /leads/{id} | Detail, Assign with department, Retry, New, Contacted, Resolved or Closed |
| POST /departments, PUT /departments/{id}, POST /departments/{id}/test | Manage routes and test notification. Omit phone to preserve it |
| PUT /settings | Save policy flags and retention days |
| POST /ai/analyze, POST /demo | Analyze with rollback, or persist a synthetic event in demo only. A configured model can still receive a redacted classification request |
| GET /analytics?days=7 | Totals, channel share, daily series, departments and publication counts |
| GET and POST /webhooks/meta and /webhooks/whatsapp | Meta challenge and signed payloads. Use /webhooks/whatsapp for WhatsApp and /webhooks/meta for Facebook and Instagram |

Use JSON requests in order. Start with POST /auth/login and body `{}` for demo. Then POST each body to /demo with the same cookie. The example assumes product 1 exists. Replaying the same event returns duplicate true.

```json
{"event":"walk-1","platform":"Instagram","kind":"Comment","customer":"walkthrough","product":1,"text":"Bhai iska price kitna hai?"}
```

```json
{"event":"walk-2","platform":"Instagram","kind":"DM","customer":"walkthrough","text":"+1 202-555-0123","consent":"yes"}
```

For moderation use `{"action":"Reject"}`. For a text post use `{"accounts":[2],"caption":"New collection","intent":"now","request":"unique-request-id"}` after checking the account ID. Specify dates as UTC ISO 8601 or include the offset. POST /posts returns a post ID. Find individual publication IDs in /records/posts.

Errors use detail, including FastAPI field errors for 422. Expect 401 for an invalid session, 403 for restricted operations, 409 for a conflicting state, 429 for throttling and 502 for synchronous provider errors. Queued provider failures appear on the publication, notification or activity log. Do not blindly retry an uncertain outcome.

## Video scheduling and approval

Only an authenticated administrator can submit a post. When ALLOW_PUBLISH is enabled, **Publish now** and **Schedule post** are the final authorization. Each destination has a durable publication record and an independent job. The API requires a stable request ID and an explicit intent, either `now` with no due time or `schedule` with a future ISO timestamp including its offset. IST is UTC+05:30. The worker stores times in UTC and checks the queue every second. A stopped PC cannot dispatch jobs. Overdue authorized jobs run on the next start.

Use POST /media with a multipart file up to 100 MB. An MP4 needs a decodable video frame. Pass the returned media ID once to POST /posts with the selected account IDs, title, description, caption with hashtags, tags and visibility. Select facebook_reel for a Facebook Reel. Instagram publishes single videos as Reels. For YouTube select private, unlisted or public. A private selection applies only to YouTube. Use a qualifying vertical or square video for Shorts.

Open Published Posts for immediate results and Scheduled Posts for future jobs. Review shows an uncertain provider outcome. Check the platform before creating another post. Retry reuses a known provider ID, container or resumable session. After a timeout, check the two lists before opening a new editor session. The editor retains its unique request key on retry. A new editor session creates a new key.

When publishing is disabled, hold=true saves a local proposal with no dispatch job. Never authorize older proposals by changing a flag. Live workers reject legacy jobs lacking per-destination authorization. Replies, moderation and WhatsApp are independent and disabled by default.

For Instagram use PUBLIC_MEDIA_URL for the HTTPS gateway. It defaults to PUBLIC_WEBHOOK_URL when unset. Keep the gateway online while processing. After a Quick Tunnel change update the media origin and restart the API. Review webhook and OAuth registrations separately. For a normal restart use scripts/start.ps1 or scripts/restart-api.ps1. The initial setup helper scripts/live.ps1 resets all outbound flags.
