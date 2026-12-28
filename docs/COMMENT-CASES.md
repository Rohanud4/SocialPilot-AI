# SocialPilot AI · Meta comment intake and complaint management

## Local rollout

The existing installation uses SQLite. An integrity-checked SQLite snapshot was created before applying revision `fe830ec14ad1` over `f53af4812bca`. The application still uses the configured database URL. No PostgreSQL server or live provider write was used in testing. Test the migration against a staging PostgreSQL database before a production rollout.

The admin can open **Customer care → Comment cases → Comment automation**. Processing starts off. For supervised evaluation select **Process new Meta comments**, turn off **Public replies** and **Privately acknowledge explicit callbacks**, and select **Review moderation and unsolicited follow-ups**. Manual moderation review leaves contact capture, lead creation and authorized sales acknowledgments independent. Existing channel automation continues under its original rules while the new feature is off. No historical replay occurs. Saving the policy affects all connected Facebook and Instagram accounts in the workspace.

## Changes by component

- New `backend/app/services/comment_intake.py` defines policy, deterministic classification refinements, catalogue resolution, pending intake, contact validation, related case grouping and localized private reply composition.
- Updated `backend/app/agents/workflow.py` routes eligible Facebook and Instagram comments through two additional LangGraph nodes. The first runs after intent classification and before moderation. The second runs after moderation and before the review exit. Both reuse the existing Gemini result and rule fallback. Contact-only inputs may skip inference. Existing ownership and pause gates run first. Private consent can link an unambiguous pending case to the lead. Declines close pending consent and clear candidate numbers.
- Updated `backend/app/models/__init__.py` and new `backend/migrations/versions/fe830ec14ad1_comment_cases.py` add product details, policy JSON and indexed comment cases with a unique comment reference. Cases link to existing messages, departments, leads and follow-ups. A complaint can exist without a confirmed customer phone or sales lead. The legacy complaints table remains tied to legacy leads.
- New `backend/app/routes/comment_cases.py` and changes in `main.py`, `routes/read.py` and `routes/crm.py` expose the new admin controls, department views and lead filters.
- Updated `services/engagement.py`, `integrations/social.py` and `workers/jobs.py` guard against public contact exposure, check private follow-up eligibility, enforce policy again at dispatch, limit retries and record outcomes. The case worker checks for recent account-specific failures over the previous hour. A recognized permission or restriction error or three recent failures blocks further attempts for this class of jobs. Check Activity Logs and provider permissions before resuming. This is a rolling guard, not a permanent administrative lock.
- New `frontend/src/components/comment-cases.tsx` and updated `frontend/src/app/page.tsx`, `frontend/src/components/directory.tsx` add the case and complaint pages, catalogue editor, policy settings and Leads panel. Views poll every seven seconds while visible. Activity Logs, Unified Inbox and Moderation Center remain the existing action surfaces.

## API

| Method and route | Purpose |
| --- | --- |
| GET and POST `/comment-policy` | Admin reads and saves the full workspace policy |
| PUT `/products/{id}/details` | Admin sets a verified decimal price, currency, description and HTTPS links |
| GET `/comment-cases` | Paginated analysis, source references, masked phone, private reply state, counts and breakdowns |
| POST `/comment-cases/search` | Same filters with sensitive search text in the JSON body |
| POST `/complaints/{id}` | Update ticket state or assign a department as admin |
| POST `/crm/search` and `/crm/export` | Existing lead directory with product, DM/comment source and ordering filters |
| POST `/comments/{id}` | Existing review and authorized provider moderation workflow |

## Complaint handling

When Meta comment intake is active, negative feedback and damage reports go to review without an automatic public response. Keep negative detection, complaint tickets, routing, private follow-up and apology DMs enabled for the full workflow. The private apology uses the standard support template in the detected language, with a catalogue product when available. A support number received in the same conversation can attach to one unambiguous open complaint. A phone number alone does not grant callback permission.

A private message with a provider ID is submitted. Provider readback verifies the message on the platform. Neither status establishes that a customer read it. A private job that remains Running for ten minutes goes to manual review on the next recovery pass unless there is already a provider ID to verify. Before any manual retry, check the original conversation and provider records.

## Automatic deletion

Open **Comment cases → Comment automation → Permanent deletion after verified apology**. Select the categories covered by the business's moderation rules and save. Hiding and deletion have separate category selections. Automatic deletion starts off and applies to new Instagram and Facebook comments only. Saving a new selection or threshold starts a fresh eligibility window. Previously received complaints are never bulk deleted.

The classifier and matching text rules must agree on a selected spam, scam, abuse, threat or harassment violation with at least 90% confidence or the higher configured threshold. The separate **Negative product feedback** category applies only to listed post IDs and an explicit request from the author to remove their own comment. The current rules recognize direct closing requests such as “Please delete my comment.” Ordinary criticism alone, damage reports and refunds remain in review. Do not enable removal where review protection or retention obligations require preserving public feedback. The system records the encrypted source and complaint ticket before attempting the private apology. The moderation worker checks every three seconds for verified private messages. It rechecks policy, account, ownership, original text and permissions before deletion. No individual approval is needed for qualifying violations. A missing DM receipt, manual takeover, disabled moderation, or insufficient evidence blocks automated deletion.

Look in the moderation history for the DELETE response status, direct object readback and elapsed time. Confirmation requires a successful Meta deletion response, a missing object response and absence from the accessible parent listing. Hidden comments can disappear from listings while still present. An uncertain result goes to manual review without repeating the write. The 30-second target depends on event delivery, classification, platform availability and DM readback.

## Decision rules and limits

- The original event and message body use existing encryption. Candidate phone numbers are separately encrypted. The case view masks them. A single valid mobile number and an explicit first-person callback request can confirm a lead. A prior opt-out, conflicting number, ambiguous number or unavailable sender prevents public confirmation. Staff should verify identity privately before acting on public details. A number alone is never consent.
- Grouping uses platform-scoped customer threads, normalized numbers when present, product or source post, and complaint category. Separate identities are never merged by phone alone. The full comment view retains follow-ups. Pending consent is displayed separately from qualified leads. A private handoff requires compatible product and customer identity.
- Product resolution uses exact catalogue name matches and stored publication metadata. Ambiguity yields Unknown Product. Pricing uses admin-entered details. Missing remote metadata is not backfilled from Meta. Product links are displayed only when available.
- Private acknowledgments for explicit callbacks have a dedicated switch and activation time. Other private follow-ups require the general private-reply switch. Both paths require enabled and verified public and DM channels, valid sender and messaging windows, the appropriate case toggle and no manual takeover. Drafts and failed attempts appear in the case view for staff follow-up. A provider ID means acceptance. API readback alone cannot establish that a customer saw a message.
- Genuine criticism creates a ticket when enabled. High-confidence violations may be hidden only with the global safety gate and configured policy. Automatic permanent deletion is independently configurable for eligible violations. Existing manual deletion requires explicit confirmation and provider success. WhatsApp forwarding remains disabled. No new switch bypasses that restriction.
- The four supported private response languages are English, Hindi, Marathi and Hinglish. Other languages need manual follow-up. Complaint apologies use the standard support template. Complaint and sales templates are deterministic. Broader Gemini categories such as hate speech have no dedicated new classifier in this release.
- Hourly limits apply to case private sends. Existing provider pacing and backoff still apply. Limits are not a distributed rate limiter. Case analytics scan filtered rows. Load testing, cross-worker contention, PostgreSQL execution and live delivery receipts remain outstanding.

## Permissions and verification

| Local verification | Result |
| --- | --- |
| Full backend pytest run | 289 passed in 91.52 seconds, including 18 new cases |
| Frontend Node test run | 7 passed |
| Next.js production build and TypeScript | Passed |
| Isolated SQLite upgrade, downgrade one revision and re-upgrade | Passed |
| Local API after reload | Live mode, scheduler and both polling workers running |
| Local dashboard and scheduler | HTTP 200 |
| Case list without authentication | HTTP 401 |

For the existing Facebook Login integration check Facebook Page read permissions (`pages_read_engagement`, `pages_read_user_content`), `pages_manage_engagement` for comment actions, `pages_messaging` for Messenger, `pages_manage_metadata` for subscriptions, and Instagram `instagram_basic`, `instagram_manage_comments` and `instagram_manage_messages`. Actual availability depends on token grants, asset access, app review and provider eligibility. See [Meta Page webhooks](https://developers.facebook.com/docs/graph-api/webhooks/getting-started/webhooks-for-pages) and [Meta comment operations](https://developers.facebook.com/docs/graph-api/reference/object/comments/).

Test files include new `backend/tests/test_comment_cases.py` and updated `frontend/tests/directory.cjs`. Isolated tests cover multilingual complaint routing, unknown and multiple products, verified pricing, private confirmation linking, number validation, duplicate handling and worker policy changes. The existing regression suite covers signed webhook handling and integrations. Dashboard rendering tests are server-rendered checks. Live Gemini quality, real private replies, moderation and customer-side visibility require separate controlled verification. No live test was sent.

