# Manager walkthrough

Keep the orange demo badge visible. Explain that history is synthetic, the graph and storage run locally, and no provider receives a message. Start at [Overview](http://localhost:3000/#Overview) and sign in with **Open local demo**. Use only synthetic details.

1. **Publishing** — Open Create Post, choose Instagram and Facebook, leave YouTube unchecked. Upload a square JPEG or PNG under 8 MB. Select Wireless Headphones, add a caption and hashtags, then simulate publishing. Wait for the worker and automatic refresh. Published Posts shows two simulated publications. For a second run choose a future IST time and cancel it under Scheduled Posts.
2. **Multilingual reply** — Open Demo Studio. Choose New identity, Instagram, Wireless Headphones and Sales inquiry. Run event. Read the Hinglish response asking for private contact. The workflow shows Sales and pending consent.
3. **Contact** — Stay on the same page and use Contact via DM. This preset provides a fictional US number and explicit callback consent. Run event. The customer ID must stay unchanged. Use unknown consent instead to see the consent question, then the Consent preset.
4. **Sales** — Read the generated LD number and WhatsApp preview. Use Replay duplicate and confirm no new action. Keep the same identity through the next step. Opening another page resets the form, although the database retains the customer.
5. **Complaint and memory** — Choose Returning customer and run the damaged product DM. The result shows existing authorization, Complaints and a new CP number without asking for the phone again. No acceptance or delivery is claimed.
6. **Review** — Open Leads. Expand WhatsApp on both records. The number is masked. Open Unified Inbox, select the same customer and take over. For another demonstration use the default customer ID on both runs. Human ownership suppresses automation until Resume.
7. **Moderation** — In Demo Studio start another identity. Choose Spam and run. Open Moderation Center, filter Review, inspect the original and choose Approve for the spam recommendation. After the worker runs, see Simulated Hide and the audit entry. A genuine complaint remains visible. Reject dismisses the recommendation.
8. **Analytics** — Compare the daily chart, department counts, publishing outcomes, WhatsApp previews and accepted count. Range controls change daily trends and platform shares. Headline totals and publishing outcomes are lifetime. Activity Logs records decisions.

For a second pass use New identity. The platform selector isolates customers, even when their displayed names match. A YouTube inquiry needs an HTTPS CONTACT_URL for an authorized contact channel. Without it the workflow requests human review.
