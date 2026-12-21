# SocialPilot AI contact and lead implementation report

19 December 2026 · Updated after the Solar Camera intake repair

## Recovery evidence

Instagram thread 5 recorded the Solar Camera pricing inquiry in private message 62. Message 63 was a delivery-verified callback question in Roman Hinglish. Message 64 answered “Haa”. Message 66 failed phone validation and message 68 supplied a valid number matching the encrypted customer record. The earlier confirmation logic omitted “Haa” and required a stored number before accepting a short answer. The catalog was empty. The workflow looked for catalog matches and dropped product details supplied in the inquiry.

The recovery checked the sequence, the original delivered prompt, the absence of later messages or withdrawals, and the absence of an existing lead. It recorded consent against the original event, retained the original activity time and created LD-000001 for Sales at the valid number's timestamp, 1:12 PM IST. The intake is Completed. The lead is New. One notification is held pending configuration. No historical reply was replayed.

## Intake rules

New inquiries enter collection and wait for missing information. Short affirmatives count only in the context of an actual callback prompt in the private conversation. A validated phone alone can appear in Contacts. Lead qualification requires a meaningful inquiry, consent and a validated number. The workflow records handover readiness before routing. Completion describes intake only. A new inquiry can reopen intake. Existing channel controls, safety review and human takeover still control reply delivery.

Names come from customer records or platform identity. Product labels can be extracted directly from the inquiry without adding to the catalog. Sales, Complaints, Marketing and General Support receive the applicable inquiries. Existing specialized routes for bulk orders and order support remain in place.

## Operator workflow

1. Open Customer Contacts for customer records and the latest lead per conversation. Search or filter by platform, team, status and IST dates. The details panel supports editing, recording callback consent and viewing history. Admin CSV exports contain sensitive data. Store them securely.
2. Open Leads to assign a department, view history, inspect notification blockers and move a lead through New, Assigned, In progress, Contacted, Resolved, Converted or Closed.
3. Use Departments to configure authorized staff numbers. Confirm opt-in for each destination. Changing a number requires new confirmation.
4. Continue handling conversations and human takeover in Unified Inbox. The existing social channel switches still apply.

## Collection and routing

Gemini analysis and LangGraph handle English, Hindi, Marathi and Hinglish. Sales, complaint and marketing inquiries prompt a private handoff. YouTube uses an HTTPS CONTACT_URL when configured or the unique connected Instagram account when available. A customer moving between platforms must provide enough context in private. The app does not infer a shared identity from similar names.

Private messages can supply a phone number and consent together or separately. Use international prefixes outside India. Validation checks the number format and region. It does not prove ownership by OTP. Public phone disclosures go to review. Simple greetings and appreciation do not require contact details.

Product and pricing requests route to Sales, defects and negative experiences to Complaints, and dealership or partnership inquiries to Marketing. Unknown products remain unspecified. Duplicate detection reuses open leads with the same conversation, department, intent, normalized inquiry and compatible product. Paraphrases may need staff review.

Phone numbers and notification previews use existing encryption. Admins and assigned department employees see full validated numbers with a copy action. Unassigned and unrelated staff receive no record. Directory access is audited without recording numbers. Consent changes and exports are audited. Withdrawing consent cancels unsent jobs. The migration ca80213e9812 adds contact_name and username to the customer model. SQLite backup integrity passed before migration. Migration dcf502123d72 adds intake state to conversations and product text and summary to conversations and leads. Alembic reported no outstanding schema changes.

## Verification

- 173 backend tests passed. Coverage includes collection, validation, consent, repeat inquiries, department routing, authorization, queue handling, receipt processing and social regressions.
- 6 frontend tests passed, including separate contacts and leads rendering and export controls. Next.js production build passed. Interactive browser workflows were not independently exercised.
- Live Gemini returned Sales for English and Hinglish price inquiries, Complaints for a Hindi damaged-product report and Business Development for a Marathi dealership inquiry. The routing rule maps dealership inquiries to Marketing.
- Of 12 retained customer identities, one qualified for Contacts and one for Leads. A scoped read returned one Sales record, zero Complaints records and zero unassigned staff records. No synthetic leads were inserted into the live database. No live customer-to-department notification was attempted.
- The backend restarted in live mode, the scheduler reported running and the frontend returned HTTP 200. All five social reply channels retained their enabled settings. Automatic moderation remains disabled.

## WhatsApp activation is blocked

During the earlier WhatsApp check, the token inspection endpoint returned HTTP 200 with is_valid=false. Sender, business phone list and template reads returned HTTP 401, code 190, subcode 467. Listed scopes do not establish usable access. There is no connected WhatsApp sender record, neither template name is configured and none of the six departments has an opted-in destination. Live delivery remains off.

Before enabling delivery, complete these steps in order.

1. Supply a valid business token through the backend secret store. Verify the app association and whatsapp_business_management and whatsapp_business_messaging access. Connect the registered sender and check its CONNECTED and VERIFIED state on the configured business account.
2. Obtain approval for the following exact template body. Set WHATSAPP_LEAD_TEMPLATE and WHATSAPP_COMPLAINT_TEMPLATE to approved names with matching WHATSAPP_LANGUAGE (default en_US).

```text
NEW CUSTOMER LEAD
Lead ID: {{1}}
Customer Name: {{2}}
Phone Number: {{3}}
Product: {{4}}
Platform: {{5}}
Customer Query: {{6}}
Department: {{7}}
Conversation Summary: {{8}}
Date: {{9}}
Time: {{10}}
```

3. Configure each authorized recipient and confirm opt-in. Verify any test-number allowlist. Verify HTTPS reachability of /webhooks/whatsapp and the business account subscription for message statuses.
4. Review pending jobs before setting ALLOW_WHATSAPP=true and restarting the backend. Eligible held jobs can resume automatically. Use an authorized internal recipient for the first delivery check.
5. Match the provider message ID to signed status callbacks. Provider acceptance stays Pending until a sent or delivered status arrives. Read counts as Delivered. Review failures before retrying. Do not blindly resend ambiguous requests.

Queue and receipt behavior was tested in isolation. Actual template acceptance, delivery and callback reception remain unverified. No Meta dashboard settings or existing credentials were changed.
