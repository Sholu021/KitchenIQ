# Merchant website review — draft only

This change addresses the request for a working product website with images and clear business information. It does not activate payments or change the billing implementation.

- The homepage introduces KitchenIQ as digital B2B restaurant subscription software, with monthly and annual prices, trial, digital delivery, support and policy links.
- Product images are same-origin files and captions identify sample data. The interactive showcase remains an illustration, not proof of customer results.
- The savings calculator presents user-selected hypothetical assumptions, not measured savings. The existing refund, cancellation and privacy disclosures remain intact.
- The public home links stay on the same website. The customer support and policy pages use the same owner-approved temporary public Gmail mailbox; update the shared support constant when a dedicated mailbox is ready.
- The merchant applicant must supply a reachable alternative phone in Razorpay's own application and respond to its verification call; do not publish private phone or KYC information on the website.
- Paid checkout remains subject to merchant approval and separate billing security review. Do not enable live keys/webhooks or process payments.
- The branch-specific Vercel configuration is intended to suppress automatic preview deployments for this draft; no manual deployments or merges are authorized.

## After explicit release approval
Verify the production homepage as an unauthenticated visitor (desktop/mobile), both image loads, login/registration links, both prices, and terms/privacy/refund/contact pages. Only then re-submit the real production website address to Razorpay. Approval remains Razorpay’s decision.
