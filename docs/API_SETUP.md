# API setup

Use [the environment templates](../backend/.env.example) for variable names. Backend precedence is process variables, then `backend/.env`, then root `.env`. Compose injects root `.env`. Next.js uses `API_URL` from `frontend/.env.local` if the default backend URL needs overriding.

## Live backend

1. Set `DEMO_MODE=false`, `SAMPLE_DATA=false` and a fresh `DATABASE_URL` such as `sqlite:///socialpilot_live.db`. Relative SQLite paths resolve under `backend`. PostgreSQL uses `postgresql+psycopg`.
2. Set a unique 12+ character `ADMIN_PASSWORD`, a 32+ character `JWT_SECRET`, and a Fernet `ENCRYPTION_KEY`. Set `EMPLOYEE_PASSWORD` and `EMPLOYEE_DEPARTMENT` if using employee login. Changing the environment password does not update a seeded account password. Keep the encryption key with its corresponding database.
3. Generate fresh keys locally using the project Python, then put them into the ignored environment file. The commands are `python -c "import secrets; print(secrets.token_urlsafe(48))"` for the JWT secret and webhook verification token (run separately), and `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` for encryption.
4. Set exact browser origin `FRONTEND_URL` and local `BACKEND_URL`. Set `PUBLIC_WEBHOOK_URL` to the HTTPS origin, with optional `PUBLIC_MEDIA_URL` for signed assets, `PUBLIC_API_URL` as the fallback public origin, and `META_WEBHOOK_BASE` if subscription health should compare a separate origin. Set `CONTACT_URL` to the official contact link used in replies when applicable. Run the migrations and start both services as in the README.
5. Keep live write flags off until configured: `ALLOW_PUBLISH`, `ALLOW_REPLIES`, `ALLOW_MODERATION`, `ALLOW_MANUAL_MODERATION`, `ALLOW_WHATSAPP`, `ALLOW_WHATSAPP_REPLIES`. Dashboard controls and connected account permissions also apply.

## Meta Graph API and Facebook Login for Business

Set `META_APP_ID`, `META_APP_SECRET`, `META_API_VERSION`, `META_VERIFY_TOKEN` and the two `META_LOGIN_CONFIG_FACEBOOK` and `META_LOGIN_CONFIG_INSTAGRAM` values. Register the exact `PUBLIC_WEBHOOK_URL/oauth/callback` in the Meta app. Use **Connected Accounts** to connect the Page and its linked professional Instagram account. The optional `FACEBOOK_PAGE_ID` and `INSTAGRAM_ACCOUNT_ID` select assets. `FACEBOOK_PAGE_ACCESS_TOKEN` and `INSTAGRAM_ACCESS_TOKEN` support existing token-based connections. The token must match the app and asset it is used with.

| Feature | Permissions requested or used by this checkout |
| --- | --- |
| Shared Page discovery, reads, and subscriptions | `pages_show_list`, `pages_read_engagement`, `pages_read_user_content`, `pages_manage_metadata` |
| Facebook content and public engagement | `pages_manage_posts`, `pages_manage_engagement` |
| Messenger | `pages_messaging`, requested through the applicable business login configuration for Messenger |
| Page-linked Instagram | `instagram_basic`, `instagram_content_publish`, `instagram_manage_comments`, `instagram_manage_messages` |

Configure Page and Instagram webhooks at `/webhooks/meta`. Subscribe to the applicable Page feed and messaging events and Instagram comments and messages. Use **Subscribe** on the connected Page where applicable. Meta signs POSTs with the app secret. `META_SYNC_MINUTES` and `SYNC_PAGES` tune synchronization. Instagram publishing requires publicly reachable signed media URLs. Actual permissions depend on Meta review and roles. Public legal URLs can be hosted using [the legal site project](../legal-site/README.md) once approved copy is available.

## Meta WhatsApp Cloud API

1. Configure a WABA and sender number, grant the token access to that asset, and set `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_PHONE_NUMBER_ID`, and `WHATSAPP_ACCESS_TOKEN`. Sender and account checks use `whatsapp_business_management`, while sends use `whatsapp_business_messaging`.
2. Subscribe the app to the WABA and configure the `messages` field for inbound and status callbacks at `/webhooks/whatsapp`, using the existing app secret and verification token.
3. Enable **Connected Accounts** for the sender. For forwarding set authorized destinations and opt-ins in **Departments**. Set `WHATSAPP_LANGUAGE`, `WHATSAPP_TEST_TEMPLATE` and approved `WHATSAPP_LEAD_TEMPLATE` and `WHATSAPP_COMPLAINT_TEMPLATE` where needed. The app checks the template language and its ten-field body. Free-form delivery requires an active chat.
4. `ALLOW_WHATSAPP` gates forwarding, and `ALLOW_WHATSAPP_REPLIES` plus `ALLOW_REPLIES` gate replies. Set `WHATSAPP_FORWARD_FROM` and `WHATSAPP_REPLIES_FROM` as ISO 8601 UTC activation times for fresh work only. Connected sender status, consent, and provider acceptance remain separate checks.

## Google OAuth and YouTube Data API v3

Enable YouTube Data API v3 in the Google Cloud project and create a web OAuth client. Register the exact `GOOGLE_REDIRECT_URI`, including the hostname and port. Configure the consent screen and authorized test users while in testing. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and optionally `YOUTUBE_CHANNEL_ID` and `YOUTUBE_REFRESH_TOKEN` for the configured channel. Connect through **Connected Accounts**.

The app requests `https://www.googleapis.com/auth/youtube.force-ssl` for comments and channel operations and `https://www.googleapis.com/auth/youtube.upload` for uploads. Comment polling uses `POLL_MINUTES`, `YOUTUBE_LIST_READS_PER_DAY`, `YOUTUBE_TEST_SECONDS`, and `YOUTUBE_TEST_INTERVAL_SECONDS`. Public uploads are subject to the API project's visibility permissions.

## AI providers

- **Gemini**. Set `AI_PROVIDER=gemini`, `GEMINI_API_KEY`, and an enabled `GEMINI_MODEL` for the Google project.
- **Ollama**. Start the local Ollama server, pull the configured model, and set `AI_PROVIDER=ollama`, `OLLAMA_BASE_URL`, and `OLLAMA_MODEL`.
- **Local rules**. Set `AI_PROVIDER=rules` to run without an AI provider key. The optional CSV import supplies product and response examples.

`PILOT_TESTING` is set by isolated test fixtures. Leave it unset for regular runtime.

## Webhook ingress and deployment

Publish a stable HTTPS origin using your approved tunnel or reverse proxy. The optional restricted gateway is `app.ingress:app` and forwards allowed webhook, OAuth and asset traffic to the backend at port 8000. Run it from `backend` with `..\.venv\Scripts\python.exe -m uvicorn app.ingress:app --host 127.0.0.1 --port 8001` and point the tunnel at port 8001. Public legal pages can run separately from this gateway.
