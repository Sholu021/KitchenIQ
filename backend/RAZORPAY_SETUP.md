# Razorpay billing configuration (draft)

Billing defaults to disabled. This document is a proposal for a separately approved rollout, not authorization to configure or enable billing.

## Plans

| Plan | Provider period | Interval | Amount (INR) |
|---|---|---:|---:|
| Pro Monthly | monthly | 1 | 2,999 |
| Pro Annual | yearly | 1 | 28,788 |

## Deployment isolation

| Backend settings | Local/CI/staging | Production |
|---|---|---|
| BILLING_MODE | test (or disabled) | live (only after approval; otherwise disabled) |
| BILLING_ENVIRONMENT | local, ci or staging | production |
| RAZORPAY_KEY_ID | rzp_test_… | rzp_live_… |
| RAZORPAY_KEY_SECRET | Test secret | Live secret |
| RAZORPAY_WEBHOOK_SECRET | Separate test webhook secret | Separate live webhook secret |
| RAZORPAY_PLAN_ID_MONTHLY / ANNUAL | Test plans | Live plans |
| Database | Isolated disposable/staging database | Production database |
| Frontend NEXT_PUBLIC_BILLING_MODE | test or unset | live or unset |

Never commit secrets or reuse secrets, plans, webhook URLs or databases across environments. Verify the actual database isolation and distinct deployment configuration before enabling either mode. A missing, unknown, or inconsistent environment/mode fails closed. Preview frontends should not point to the production billing API. CI must use only mocked provider endpoints and a temporary PostgreSQL service.

Legacy subscription records without verified mode, plan and paid-through fields are deliberately not assigned a mode or granted paid entitlement. Reconcile any existing records manually with provider evidence before rollout; don't reclassify their mode based on guesswork. No migration runs on a real database under this PR.

## Verification and lifecycle

Checkout signatures authenticate the callback, not payment. The API independently fetches the provider subscription, payment and invoice. It checks exact provider plan/currency/price, subscription ownership, captured non-refunded payment, paid invoice, and matching provider billing period. New access is granted only for an independently verified current charge, not an authorization/mandate. The ledger prevents cross-subscription payment/invoice reuse. Existing verified paid access lasts until its paid-through date even if renewal is pending, halted, paused or cancelled. Expired paid access is downgraded by the authenticated API. Refund policies and reconciliation of refunds after previously verified access require separate review before paid launch.

Webhook events are authenticated using the raw signed body and provider event ID with a separate signed-body digest; duplicate deliveries are idempotent. Unsupported events are ignored. Older subscriptions cannot update current entitlement, and provider state is fetched before reconciliation. A charged event with incomplete provider evidence remains retryable. Subscribe to authenticated, activated, charged, pending, halted, paused, resumed, cancelled, expired and completed subscription events in the correct environment only after explicit staging approval.

Reference: [Razorpay subscriptions workflow](https://razorpay.com/docs/my/payments/subscriptions/workflow), [invoice API](https://razorpay.com/docs/api/payments/invoices/fetch-with-id), [subscription SDK examples](https://github.com/razorpay/razorpay-python/blob/master/documents/subscription.md), [subscription webhooks](https://razorpay.com/docs/webhooks/subscriptions).

## Release gates

1. Review migration and full isolated CI; no live database migration.
2. Reverify separate staging database, test credentials and webhook before any approved staging exercise.
3. Verify actual provider payloads for each payment method, renewal, cancellation and authorization-only payment; define refund/reconciliation policy.
4. Obtain merchant approval and explicit approval of production rollout. Keep paid onboarding disabled until then.

## Draft rollout and rollback

The migration blocks existing non-trial Pro accounts before schema changes. Stop and reconcile
each against independently verified merchant, mode, subscription, invoice and charge records.
Prepare a separately reviewed import if any exist. Never clear tiers to bypass the guard.
Rehearse on disposable PostgreSQL with synthetic rows. Require a verified restore before release.
On rollback suspend checkout and webhook processing, preserve the schema and ledger, and
restore only a compatible application with billing disabled. Reconcile pending events before resuming.
Do not run a destructive downgrade.

In isolated staging verify refund.processed and payment.refunded with provider-shaped samples.
A confirmed full refund removes access from the matching current payment. Partial refunds
are flagged for review without shortening access. Reconcile unknown payments and exhausted
retries manually. Confirm commercial policy, disputes and live payload compatibility before launch.
