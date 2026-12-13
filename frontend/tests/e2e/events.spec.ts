import { randomUUID } from 'node:crypto';
import { expect, test } from '@playwright/test';
import type { components } from '../../src/api/generated/schema';
import { localDateTime } from '../../src/features/events/utils/time';

// Use a disposable local/test database: event deletion is not implemented yet.
test('F4 customer creates, reads and edits a real event', async ({ page, request }) => {
  test.setTimeout(60_000);
  const referenceResponse = await request.get('/api/v1/reference');
  expect(referenceResponse.status()).toBe(200);
  const reference = (await referenceResponse.json()) as components['schemas']['ReferenceRead'];
  const city = reference.cities[0];
  if (!city) throw new Error('Reference cities are missing');
  const email = `f4-${randomUUID()}@example.com`;
  const password = 'EventKit-local-test-123!';
  await page.goto('/register');
  await page.getByLabel('Имя', { exact: true }).fill('F4 Тестовый заказчик');
  await page.getByLabel('Электронная почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Создать аккаунт' }).click();
  await expect(page.getByText('Аккаунт создан. Теперь войдите.')).toBeVisible();
  await page.getByLabel('Электронная почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await expect(page).toHaveURL(/\/customer$/);
  await page.goto('/customer/events/new');
  const title = `F4 Конференция ${randomUUID()}`;
  await page.getByLabel('Название мероприятия').fill(title);
  await page.getByLabel('Город', { exact: true }).selectOption(city.id);
  await page.getByLabel('Тип мероприятия').selectOption('conference');
  await page.getByLabel('Формат события').selectOption('talks');
  await page.getByRole('button', { name: 'Продолжить' }).click();
  await page
    .getByLabel('Дата и время начала')
    .fill(localDateTime(new Date(Date.now() + 86400000 * 7).toISOString(), city.timezone));
  await page.getByLabel('Количество гостей').fill('60');
  await page.getByLabel('Бюджет, ₽').fill('150000');
  await page.getByRole('button', { name: 'Продолжить' }).click();
  await page.getByLabel('Wi-Fi').selectOption('required');
  await page.getByRole('button', { name: 'Продолжить' }).click();
  await page.getByRole('button', { name: 'Создать мероприятие' }).click();
  await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Параметры мероприятия' })).toBeVisible();
  const detailUrl = page.url();
  await page.reload();
  await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
  await page.getByRole('link', { name: 'Редактировать' }).click();
  await page.getByLabel('Название мероприятия').fill(`${title} обновлено`);
  for (let i = 0; i < 3; i++) await page.getByRole('button', { name: 'Продолжить' }).click();
  await page.getByRole('button', { name: 'Сохранить изменения' }).click();
  await expect(page).toHaveURL(detailUrl);
  await expect(
    page.getByRole('heading', { name: `${title} обновлено`, exact: true }),
  ).toBeVisible();
  await page.goto('/customer/events');
  await expect(page.getByRole('link', { name: `${title} обновлено`, exact: true })).toBeVisible();
});
