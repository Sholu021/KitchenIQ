import { test, expect } from '@playwright/test';

async function openBilling(page, checkoutResponse, verificationResponse) {
  let loggedIn = false;
  let opened = 0;
  let verifies = 0;
  // All provider and app API traffic is mocked; no real Razorpay script or payments.
  await page.addInitScript(() => {
    window.Razorpay = class {
      constructor(options) { this.options = options; }
      open() {
        window.dispatchEvent(new Event('mock-checkout-opened'));
        this.options.handler({
          razorpay_payment_id: 'pay_test',
          razorpay_subscription_id: 'sub_test',
          razorpay_signature: 'a'.repeat(64),
        });
      }
    };
  });
  await page.exposeFunction('recordCheckoutOpened', () => { opened += 1; });
  await page.addInitScript(() => window.addEventListener('mock-checkout-opened', () => window.recordCheckoutOpened()));
  await page.route('https://checkout.razorpay.com/**', route => route.abort());
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    const reply = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path.endsWith('/auth/me')) return loggedIn ? reply({ role: 'Owner', organization_id: 987654, full_name: 'Billing Test User' }) : reply({ detail: 'Not authenticated' }, 401);
    if (path.endsWith('/auth/demo')) {
      loggedIn = true;
      return reply({ role: 'Owner', organization_id: 987654, user_name: 'Billing Test User' });
    }
    if (path.endsWith('/auth/organization')) return reply({ name: 'Isolated Billing', subscription_tier: 'Free', subscription_status: 'active' });
    if (path.endsWith('/billing/subscriptions/verify')) {
      verifies += 1;
      return reply(verificationResponse, verificationResponse.status === 'pending' ? 202 : 200);
    }
    if (path.endsWith('/billing/subscriptions')) {
      expect(route.request().postDataJSON()).toEqual({ billing_cycle: 'annual', billing_mode: 'test' });
      return reply(checkoutResponse);
    }
    return reply([]);
  });
  await page.goto('/login');
  await page.getByRole('button', { name: /explore demo account/i }).click();
  await expect(page).toHaveURL(/dashboard$/);
  await page.goto('/settings');
  await page.getByRole('button', { name: /subscribe @/i }).click();
  await expect(page.getByRole('heading', { name: 'Checkout Order Summary' })).toBeVisible();
  return { opened: () => opened, verifies: () => verifies };
}

const validCheckout = { billing_cycle: 'annual', billing_mode: 'test', key_id: 'rzp_test_key', subscription_id: 'sub_test', currency: 'INR', amount_paise: 2878800 };

test('mismatched checkout price never opens provider', async ({ page }) => {
  const counters = await openBilling(page, { ...validCheckout, amount_paise: 1 }, { status: 'active', tier: 'Pro' });
  const dialog = page.waitForEvent('dialog');
  const click = page.getByRole('button', { name: 'Open Secure Checkout' }).click();
  const message = await dialog;
  expect(message.message()).toContain('do not match');
  await message.accept();
  await click;
  expect(counters.opened()).toBe(0);
  expect(counters.verifies()).toBe(0);
});

test('pending verification never announces Pro activation', async ({ page }) => {
  const counters = await openBilling(page, validCheckout, { status: 'pending', tier: 'Free' });
  const dialog = page.waitForEvent('dialog');
  const click = page.getByRole('button', { name: 'Open Secure Checkout' }).click();
  const message = await dialog;
  expect(message.message()).toContain('Do not pay again');
  expect(message.message()).not.toContain('now active');
  await message.accept();
  await click;
  expect(counters.opened()).toBe(1);
  expect(counters.verifies()).toBe(1);
});
