import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

async function switchRole(page, role) {
  await page.getByRole('button', { name: 'Sign out', exact: true }).click();
  await page.getByRole('button', { name: 'Explore as ' + role, exact: true }).click();
}

test('dispatcher keyboard navigation and WCAG checks on a desktop board', async ({ page }) => {
  await page.goto('/en/');
  await page.getByRole('button', { name: 'Explore as dispatcher' }).click();
  await expect(page.getByRole('heading', { name: 'Dispatch overview' })).toBeVisible();
  await page.reload();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Skip to main content' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main')).toBeFocused();
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  expect(result.violations).toEqual([]);
});

test('switches from English to Turkish and fits a narrow mobile screen', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/en/');
  await page.getByRole('button', { name: 'Explore as technician' }).click();
  await expect(page.getByRole('heading', { name: 'My service board' })).toBeVisible();
  await page.getByRole('link', { name: 'Türkçe', exact: true }).click();
  await expect(page.locator('html')).toHaveAttribute('lang', 'tr');
  await expect(page.getByRole('heading', { name: 'Servis panom' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Yeni iş emri' })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});

test('creates and completes a work order through dispatcher and technician roles', async ({ page }) => {
  const uniqueTitle = 'Browser test · washer cuts out ' + Date.now();
  const futureVisit = new Date(Date.now() + 1000 * 60 * 60 * 24 * 5 + Math.random() * 1000 * 60 * 60 * 240);
  await page.goto('/en/');
  await page.getByRole('button', { name: 'Explore as dispatcher' }).click();
  await page.getByRole('link', { name: 'New work order', exact: true }).click();
  await page.getByLabel('Issue title', { exact: true }).fill(uniqueTitle);
  await page.getByLabel('Appliance', { exact: true }).selectOption('washer');
  await page.getByLabel('Customer name').fill('Test Customer');
  await page.getByLabel('District').fill('Kadıköy');
  await page.getByLabel('Service address').fill('Fictional Test Avenue 1');
  await page.getByLabel('Reported issue', { exact: true }).fill('The machine shuts down before the spin cycle.');
  await page.getByRole('button', { name: 'Create work order' }).click();
  await expect(page.getByRole('heading', { name: uniqueTitle })).toBeVisible();
  const jobUrl = page.url();

  await page.getByLabel('Technician', { exact: true }).selectOption({ label: 'Emre Kaya' });
  await page.getByLabel('Visit start').fill(futureVisit.toISOString().slice(0, 16));
  await page.getByRole('button', { name: 'Schedule visit' }).click();
  await expect(page.getByRole('status')).toHaveText('Visit saved.');

  await switchRole(page, 'technician');
  await page.goto(jobUrl);
  await page.getByRole('button', { name: 'Start diagnosis' }).click();
  const parts = page.getByRole('form', { name: 'Request parts' });
  await parts.getByLabel('Service note').fill('The drain pump failed during diagnostics.');
  await parts.getByLabel('Part name').fill('Drain pump');
  await parts.getByLabel('Quantity').fill('2');
  await parts.getByRole('button', { name: 'Request parts' }).click();
  await expect(page.getByRole('heading', { name: 'Parts request', exact: true })).toBeVisible();

  await switchRole(page, 'dispatcher');
  await page.goto(jobUrl);
  const approval = page.getByRole('form', { name: 'Approve parts' });
  await approval.getByLabel('Service note').fill('Approved two matching parts.');
  await approval.getByRole('button', { name: 'Approve parts' }).click();
  await expect(page.getByText('Approved by', { exact: true })).toBeVisible();

  await switchRole(page, 'technician');
  await page.goto(jobUrl);
  const completion = page.getByRole('form', { name: 'Complete repair' });
  await completion.getByLabel('Service note').fill('Installed the new pump and verified an entire cycle.');
  await completion.getByRole('button', { name: 'Complete repair' }).click();
  await expect(page.getByRole('region', { name: 'Work order history' }).getByText('Repair completed', { exact: true })).toBeVisible();
  await expect(page.getByText('This work order is complete.', { exact: true })).toBeVisible();
});
