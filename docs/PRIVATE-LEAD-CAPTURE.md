# SocialPilot AI private lead capture

Deployment on 21 December 2026. All times in this report use IST.

## Operation

Open AI Agent Configuration and expand Private lead capture. The master control, Instagram and Messenger are enabled. First relevant reply is selected, with one reminder, existing customer recognition, automatic assignment and handover on an explicit human request. These controls are separate from the existing channel delivery switches. They never enable public contact requests or WhatsApp forwarding. Department response instructions use reviewed choices for model, issue, quantity, city or context. This limits unsupported promises and pricing disclosures.

A greeting gets a short clarification. An enquiry can prompt for a callback in the first or second relevant response. Phone validation accepts Indian mobile numbers and international mobile or mixed mobile/fixed plans with a country code. Validation checks numbering plans, not possession of a SIM. A customer can decline and remain in chat. A number alone does not qualify a lead. For conversational consent, a short affirmative follows a delivered private consent question. Explicit requests to call with a number are supported. A changed number requires fresh consent. Revocation removes the active contact number and cancels pending notifications. Original inbox messages remain subject to existing retention.

Customer identity uses the connected account and platform sender ID. An Instagram username never establishes a Facebook identity. Matching open enquiries reuse existing leads. Product, department and enquiry differences can create a separate lead. A repeated provider event is skipped. Human takeover stops AI delivery until resumed.

## Records

Conversation state is stored in conversations.capture. Turn history records stage transitions. Language and consent time are saved with the lead. CRM uses the existing customer and thread foreign keys for the name, account, platform identifier, protected phone and conversation. Administrators can view the platform ID in details. Consent is checked separately from lead status. The workflow keeps contact numbers out of state JSON and uses the existing encrypted customer phone field. Saved AI summaries use the classifier output when available and sanitized rule summaries otherwise.

The stages are NEW_CUSTOMER, INTENT_DETECTED, CONTACT_REQUESTED, AWAITING_CONTACT, AWAITING_CONSENT, CONTACT_VALIDATED, LEAD_CREATED, DEPARTMENT_ASSIGNED, CONTACT_DECLINED and HUMAN_HANDOVER. Not every conversation passes through every stage. Unassigned leads stay with administrators when assignment is off. Department routing covers Sales, Complaints, Customer Support, Marketing and General Support. Existing manual assignments take precedence.

## Implementation

- backend/app/services/capture.py and collection.py implement private intake, local language fallback, phone handling and prompts.
- backend/app/agents/workflow.py and provider.py extend LangGraph and supply recent, redacted private context to the configured Gemini classifier.
- backend/app/models/__init__.py, schemas/__init__.py and migrations/versions/f53af4812bca_private_capture.py add nullable JSON fields and validate controls.
- backend/app/routes/api.py, read.py and crm.py expose settings, conversation state and consent metadata.
- backend/app/integrations/social.py and services/automation.py recheck disabled capture and refused consent before dispatch.
- frontend/src/components/lead-capture.tsx, records.tsx and directory.tsx add settings and workflow details.
- backend/tests/test_private_capture.py exercises private intake and deployment settings.

## Verification

A SQLite backup was made before the additive migration. A separate copy passed integrity and row count checks after migration. Live counts immediately after restart matched the original 13 customers, 2 leads, 13 conversations, 3 connected accounts and 13 publication records.

261 backend tests and six frontend tests passed. TypeScript and the production build passed. An isolated two-process Messenger exercise restored AWAITING_CONSENT from SQLite in a new Python process and created one assigned lead after Yes. These checks do not establish live provider delivery.

Automatic moderation, automatic hiding and WhatsApp forwarding stayed off. Publishing and YouTube were not used to send test content.

## Live verification, 12:29 PM IST

The frontend served HTTP 200 and the deployed bundle included the lead controls. Backend health showed live mode and a running scheduler. Both DM channels were enabled and previously verified. Read-only checks matched the sender, recipient, provider ID and text for the latest stored Facebook Messenger reply (local message 55, December 19) and Instagram DM reply (local message 93, December 21 at 11:19 AM). Both predate this release. Two existing Instagram Sales leads have a saved contact and affirmative consent. These are historical records.

The reported new messages had not appeared in the database or the Graph API conversation reads. Both inbox requests returned HTTP 200. Additional Facebook other-folder and Instagram requests-folder queries did not reveal the tests. The latest tokens were usable for those reads. Both workers continued polling successfully. Facebook Page and Instagram subscriptions include messages, but their existing callback domains were unreachable. The current gateway responded to /ready. No Meta app settings, verification tokens or OAuth addresses were changed. Callback failure affects push delivery. It does not explain why the Graph API omitted these messages.

End-to-end qualification of the two new live enquiries is pending. Do not count prior replies or isolated tests as fresh production results.
