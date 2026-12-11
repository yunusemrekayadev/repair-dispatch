import { mkdir } from 'node:fs/promises';
import { chromium, devices } from 'playwright';

const baseURL = process.env.REPAIR_TEST_URL ?? 'http://127.0.0.1:4193';
const path = 'docs/screenshots/';
const browser = await chromium.launch();
await mkdir(path, { recursive: true });

async function capture(page, name) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.all([...document.images].map((image) => image.decode()));
  });
  await page.screenshot({ path: path + name + '.png', fullPage: true, animations: 'disabled' });
}

try {
  const desktop = await browser.newPage({ baseURL, viewport: { width: 1440, height: 1000 } });
  await desktop.goto('/en/');
  await desktop.getByRole('button', { name: 'Explore as dispatcher' }).click();
  await desktop.getByRole('heading', { name: 'Dispatch overview' }).waitFor();
  await capture(desktop, 'board-en');
  await desktop.getByRole('table').getByRole('link', { name: 'Refrigerator running warm' }).click();
  await desktop.getByRole('heading', { name: 'Refrigerator running warm' }).waitFor();
  await capture(desktop, 'job-en');

  const mobile = await browser.newPage({ ...devices['iPhone 13'], baseURL, deviceScaleFactor: 1 });
  await mobile.goto('/tr/');
  await mobile.getByRole('button', { name: 'Teknisyen olarak keşfet' }).click();
  await mobile.getByRole('table').getByRole('link', { name: 'Fırın fanı program sırasında duruyor' }).click();
  await mobile.getByRole('heading', { name: 'Fırın fanı program sırasında duruyor' }).waitFor();
  await capture(mobile, 'technician-tr-mobile');
} finally {
  await browser.close();
}
