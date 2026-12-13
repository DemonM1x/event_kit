import { randomUUID } from 'node:crypto';
import { expect, test } from '@playwright/test';
import type { components } from '../../src/api/generated/schema';
import { localDateTime } from '../../src/features/events/utils/time';

// Run with a disposable development/test database, never production.
test('F6 real recommendation generation and saved history', async ({ page, request }) => {
  test.setTimeout(90_000);
  const referenceResponse = await request.get('/api/v1/reference');
  expect(referenceResponse.status()).toBe(200);
  const reference = (await referenceResponse.json()) as components['schemas']['ReferenceRead'];
  const city = reference.cities[0];
  if (!city) throw new Error('Reference cities are missing');
  const email = `f6-${randomUUID()}@example.com`;
  const password = 'EventKit-local-test-123!';
  await page.goto('/register');
  await page.getByLabel('Имя', { exact: true }).fill('F6 Тестовый заказчик');
  await page.getByLabel('Электронная почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Создать аккаунт' }).click();
  await expect(page.getByText('Аккаунт создан. Теперь войдите.')).toBeVisible();
  await page.getByLabel('Электронная почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await expect(page).toHaveURL(/\/customer$/);
  await page.goto('/customer/events/new');
  const title = `F6 Конференция ${randomUUID()}`;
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
  await page.getByRole('button', { name: 'Продолжить' }).click();
  await page.getByRole('button', { name: 'Создать мероприятие' }).click();
  await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
  await page.getByRole('link', { name: 'Подобрать комплект', exact: true }).click();
  const generated = page.waitForResponse(
    (response) =>
      response.url().endsWith('/recommendation-runs') && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Подобрать комплект', exact: true }).click();
  const response = await generated;
  expect(response.status()).toBe(201);
  const run = (await response.json()) as components['schemas']['RecommendationRunRead'];
  expect(response.request().headers()['idempotency-key']).toMatch(/^[a-f0-9-]{36}$/i);
  await expect(page).toHaveURL(new RegExp(`/recommendations/${run.id}$`));
  await expect(page.getByRole('heading', { name: 'Результаты подбора' })).toBeVisible();
  if (run.status === 'ok') {
    await expect(page.getByRole('heading', { name: 'Сметы и состав комплектов' })).toBeVisible();
    expect(run.bundles.length).toBeGreaterThan(0);
    if (run.bundles.length > 1)
      await expect(page.getByRole('heading', { name: 'Сравнение комплектов' })).toBeVisible();
  } else {
    expect(run.status).toBe('no_match');
    await expect(
      page.getByRole('heading', {
        name: /Подходящие комплекты не найдены|Не удалось найти комплект в пределах поиска/,
      }),
    ).toBeVisible();
  }
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Результаты подбора' })).toBeVisible();
  await page.getByRole('link', { name: '← К истории подборов' }).click();
  await expect(page.getByRole('heading', { name: 'История подборов' })).toBeVisible();
  await page.getByRole('link', { name: 'Посмотреть результат' }).first().click();
  await expect(page).toHaveURL(new RegExp(`/recommendations/${run.id}$`));
});
