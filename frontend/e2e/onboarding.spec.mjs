import { test, expect } from '@playwright/test';

async function enterDemoAndOpenOnboarding(page, statusHandler, waitForDashboardStatus) {
  let demoAuthenticated = false;

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;

    if (path.endsWith('/auth/me')) {
      if (!demoAuthenticated) {
        await route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ detail: 'Not authenticated' }) });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ role: 'Owner', organization_id: 987654, full_name: 'KitchenIQ Test User' }),
      });
      return;
    }
    if (path.endsWith('/auth/demo')) {
      demoAuthenticated = true;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ role: 'Owner', organization_id: 987654, user_name: 'KitchenIQ Test User' }),
      });
      return;
    }
    if (path.endsWith('/auth/organization')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ name: 'KitchenIQ Isolated Demo', subscription_tier: 'Free' }),
      });
      return;
    }
    if (path.endsWith('/onboarding/status')) {
      await statusHandler(route);
      return;
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) });
  });

  await page.goto('/login');
  await page.getByRole('button', { name: /explore demo account/i }).click();
  await expect(page).toHaveURL(/dashboard$/);
  if (waitForDashboardStatus) await waitForDashboardStatus();
  await page.goto('/onboarding');
}

test('renders server-derived onboarding progress and refreshes it on revisit', async ({ page }) => {
  let status = {
    completed: false,
    steps: {
      ingredients: { completed: true, required: true },
      opening_stock: { completed: false, required: true },
      recipes: { completed: false, required: false },
      first_sale: { completed: false, required: false },
      ai_insights: { completed: false, required: false, tracking_supported: false },
    },
    progress_percentage: 50,
    required_steps_completed: 1,
    required_steps_total: 2,
    next_step: 'opening_stock',
  };

  await enterDemoAndOpenOnboarding(page, async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(status) });
  });

  await expect(page.getByText('1 of 2 required steps complete')).toBeVisible();
  await expect(page.getByText('50%', { exact: true })).toBeVisible();
  await expect(page.getByText('Verified from your restaurant data')).toBeVisible();

  status = {
    ...status,
    completed: true,
    steps: {
      ...status.steps,
      opening_stock: { completed: true, required: true },
    },
    progress_percentage: 100,
    required_steps_completed: 2,
    next_step: null,
  };

  await page.reload();
  await expect(page.getByText('2 of 2 required steps complete')).toBeVisible();
  await expect(page.getByText('100%', { exact: true })).toBeVisible();
  await expect(page.getByRole('status')).toContainText('Your required setup is complete');
});

test('keeps the onboarding checklist usable on a narrow mobile viewport', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await enterDemoAndOpenOnboarding(page, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        completed: false,
        steps: {
          ingredients: { completed: false, required: true },
          opening_stock: { completed: false, required: true },
          recipes: { completed: false, required: false },
          first_sale: { completed: false, required: false },
          ai_insights: { completed: false, required: false, tracking_supported: false },
        },
        progress_percentage: 0,
        required_steps_completed: 0,
        required_steps_total: 2,
        next_step: 'ingredients',
      }),
    });
  });

  await expect(page.getByRole('heading', { name: 'Let’s set up your kitchen.' })).toBeVisible();
  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(hasHorizontalOverflow).toBe(false);
  await expect(page.getByRole('link', { name: /open/i }).first()).toBeVisible();
});


test('deduplicates simultaneous focus and visibility onboarding refreshes', async ({ page }) => {
  let statusRequestCount = 0;
  let releaseStatusResponse;
  const pendingStatusResponse = new Promise((resolve) => {
    releaseStatusResponse = resolve;
  });
  const status = {
    completed: false,
    steps: {
      ingredients: { completed: false, required: true },
      opening_stock: { completed: false, required: true },
      recipes: { completed: false, required: false },
      first_sale: { completed: false, required: false },
      ai_insights: { completed: false, required: false, tracking_supported: false },
    },
    progress_percentage: 0,
    required_steps_completed: 0,
    required_steps_total: 2,
    next_step: 'ingredients',
  };

  let dashboardRequestHandled = false;
  await enterDemoAndOpenOnboarding(page, async (route) => {
    // The Dashboard progress card performs its own initial status query.
    // Let that request finish before measuring the onboarding page's
    // focus/visibility refresh deduplication behavior.
    if (!dashboardRequestHandled) {
      dashboardRequestHandled = true;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(status),
      });
      return;
    }

    statusRequestCount += 1;
    await pendingStatusResponse;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(status),
    });
  }, async () => {
    // Do not navigate away until the dashboard's query has actually completed.
    await expect.poll(() => dashboardRequestHandled).toBe(true);
  });

  await expect.poll(() => statusRequestCount).toBe(1);
  await page.evaluate(() => {
    window.dispatchEvent(new Event('focus'));
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await page.waitForTimeout(100);

  expect(statusRequestCount).toBe(1);
  releaseStatusResponse();
  await expect(page.getByText('0 of 2 required steps complete')).toBeVisible();
});
