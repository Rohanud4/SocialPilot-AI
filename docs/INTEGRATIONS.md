# Social account implementation checklist

- [x] Inspect backend, UI, database, worker, LangGraph, installed dependencies, Next guides and credential availability.
- [x] Add account diagnostics, durable incoming event storage, media metadata, approval controls and migration.
- [x] Instagram via existing Page-linked Facebook Login. Discover profiles, import media and comments, handle private replies and publish carousels.
- [x] Facebook Page OAuth, scoped reads, Page subscription, posts, comments and Messenger.
- [x] YouTube offline OAuth, channel metrics, uploads, visibility, tags and bounded comment polling.
- [x] Account cards, publishing UI, restricted tunnel gateway, deployment and credential guide.
- [x] Verify the public Cloudflare gateway. /ready returned 200, unauthenticated /webhooks/meta returned 403 and /workspace and /auth/login returned 404.
- [ ] Verify the challenge from the owner's Meta app after authorization.
- [x] Run mocked provider, regression, migration, frontend and local checks.
- [ ] Owner-authorized read checks on actual accounts. No live write tests.
