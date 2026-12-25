import { test, expect } from '@playwright/test';

async function isolatePublicSite(page) {
  await page.route('**/api/v1/**', route => route.fulfill({
    status: 401,
    contentType: 'application/json',
    body: JSON.stringify({ detail: 'Not authenticated' }),
  }));
}

test('merchant-facing home shows product imagery, subscription prices and policy links', async ({ page }) => {
  test.setTimeout(60000);
  await isolatePublicSite(page);
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByText('KitchenIQ is subscription-based restaurant operations software', { exact: false })).toBeVisible();
  for (const name of [/inventory workspace showing stock quantities/i, /recipe book showing dish ingredients/i]) {
    const image = page.getByRole('img', { name });
    await image.scrollIntoViewIfNeeded();
    await expect(image).toBeVisible();
    await expect.poll(() => image.evaluate(img => img.complete && img.naturalWidth > 0)).toBe(true);
    await expect(image).toHaveAttribute('src', /^\/product-screenshots\//);
  }
  const pricing = page.locator('#pricing');
  await expect(pricing.getByText('Monthly plan: ₹2,999/month. Annual plan: ₹28,788 billed yearly.')).toBeVisible();
  await pricing.getByRole('button', { name: 'Annual', exact: true }).click();
  await expect(pricing.getByText('₹28,788 billed annually', { exact: true })).toBeVisible();
  await expect(pricing.getByText(/paid checkout is subject to payment-provider approval/i)).toBeVisible();
  await expect(pricing.getByText(/access is provided online/i)).toBeVisible();
  const outbound = await page.locator('a[href]').evaluateAll(links =>
    links.map(a => new URL(a.href)).filter(u => /^https?:$/.test(u.protocol) && u.origin !== location.origin).map(u => u.href)
  );
  expect(outbound).toEqual([]);
  for (const path of ['/terms', '/privacy', '/refund-cancellation', '/support']) {
    const link = page.locator(`a[href="${path}"]`).first();
    await expect(link).toBeVisible();
  }
});

for (const [path, heading] of [
  ['/terms', 'Terms of Service'],
  ['/privacy', 'Privacy Policy'],
  ['/refund-cancellation', 'Refund & Cancellation Policy'],
  ['/support', 'We’re here to help.'],
]) {
  test(`public policy and contact page loads: ${path}`, async ({ page }) => {
    await isolatePublicSite(page);
    await page.goto(path);
    await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: /Back to KitchenIQ/ })).toHaveAttribute('href', '/');
    const support = page.getByRole('link', { name: /sholuraj77@gmail\.com/ });
    await expect(support).toBeVisible();
    await expect(support).toHaveAttribute('href', 'mailto:sholuraj77@gmail.com');

  });
}

test('merchant homepage remains usable on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await isolatePublicSite(page);
  await page.goto('/');
  await expect(page.getByRole('img', { name: /inventory workspace/i })).toBeVisible();
  await page.getByRole('button', { name: 'Toggle navigation menu' }).click();
  await page.getByRole('link', { name: 'Pricing', exact: true }).first().click();
  await expect(page.locator('#pricing')).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('savings calculator uses a user-selected scenario instead of a measured savings claim', async ({ page }) => {
  await isolatePublicSite(page);
  await page.goto('/');
  const target = page.getByLabel('Assumed waste reduction');
  await target.fill('0');
  await expect(page.locator('#roi').getByText('₹0.00', { exact: true })).toHaveCount(2);
  await expect(page.getByText(/not measured savings or a guarantee/i)).toBeVisible();
});
