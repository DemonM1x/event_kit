import { randomUUID } from 'node:crypto';
import { expect, test, type Page } from '@playwright/test';

async function registerAndLogin(page: Page, role: 'customer' | 'seller') {
  const email = `f1-${randomUUID()}@example.com`;
  const password = 'EventKit-local-test-123!';
  await page.goto('/register');
  await page.getByLabel('Имя', { exact: true }).fill('Тестовый пользователь');
  await page.getByLabel('Электронная почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  await page.getByLabel('Тип аккаунта').selectOption(role);
  await page.getByRole('button', { name: 'Создать аккаунт' }).click();
  await expect(page.getByText('Аккаунт создан. Теперь войдите.')).toBeVisible();
  await page.getByLabel('Электронная почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/${role}$`));
}

test('E01: customer registration, login, reload, profile, cross-tab logout and route protection', async ({
  page,
  context,
}) => {
  await registerAndLogin(page, 'customer');
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Кабинет заказчика' })).toBeVisible();
  await page.getByRole('link', { name: 'Профиль', exact: true }).click();
  await page.getByLabel('Имя', { exact: true }).fill('Изменённое имя');
  await page.getByRole('button', { name: 'Сохранить' }).click();
  await expect(page.getByText('Изменения сохранены.')).toBeVisible();
  const second = await context.newPage();
  await second.goto('/customer');
  await expect(second.getByRole('heading', { name: 'Кабинет заказчика' })).toBeVisible();
  await page.getByRole('button', { name: 'Выйти' }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(second).toHaveURL(/\/login$/);
  await page.goto('/profile');
  await expect(page).toHaveURL(/\/login$/);
});

test('seller is redirected away from customer routes', async ({ page }) => {
  await registerAndLogin(page, 'seller');
  await page.goto('/customer');
  await expect(page).toHaveURL(/\/seller$/);
  await expect(page.getByRole('heading', { name: 'Кабинет поставщика' })).toBeVisible();
});
