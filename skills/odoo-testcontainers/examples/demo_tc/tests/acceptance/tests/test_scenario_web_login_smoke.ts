import { expect, test } from '@playwright/test';

test('Odoo login form loads for the demo database', async ({ page }) => {
  const odooUrl = process.env.ODOO_URL;
  const database = process.env.ODOO_DATABASE;
  if (!odooUrl || !database) throw new Error('ODOO_URL and ODOO_DATABASE are required');

  const loginUrl = new URL('/web/login', odooUrl);
  loginUrl.searchParams.set('db', database);
  await page.goto(loginUrl.toString());

  await expect(page.locator('form.oe_login_form')).toBeVisible();
  await expect(page.locator('input[name="login"]')).toBeVisible();
  await expect(page.locator('input[name="password"]')).toBeVisible();
});
