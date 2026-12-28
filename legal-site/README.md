# SocialPilot AI legal pages

The three HTML files in `review/` are working drafts. Fill in the bracketed fields and obtain company approval for the entire text before copying the final files to `public/`. The app serves those files directly and the Vercel configuration publishes only `public/`.

On Vercel, use `legal-site` as the project root with the Other framework preset, no build command and `public` as the output directory. Use a public production domain with no visitor authentication.

Check `/privacy-policy`, `/terms-of-service` and `/data-deletion` on that domain without signing in or sending special headers. Each URL should return HTTP 200 with the approved HTML and no redirect or interstitial. Use the verified HTTPS URLs in Meta.

The data deletion page provides user instructions. It does not implement Meta's signed data deletion callback.
