import { expect, test } from '@playwright/test';
import readyFixture from '../../../contracts/examples/healthReady/response.json' with { type: 'json' };

test('loads the SPA with valid config and supports deep links', async ({ page }) => {
  await page.goto('/');
  await expect(
    page.getByRole('heading', { name: 'Соберите мероприятие в одном месте' }),
  ).toBeVisible();
  await page.goto('/missing');
  await expect(page.getByRole('heading', { name: 'Страница не найдена' })).toBeVisible();
  await page.getByRole('link', { name: 'На главную' }).click();
  await expect(page).toHaveURL(/\/$/);
});

test('proxies actual backend readiness through the frontend origin', async ({ request }) => {
  const response = await request.get('/health/ready');
  expect(response.status()).toBe(200);
  expect(response.headers()['content-type']).toContain('application/json');
  expect(await response.json()).toEqual(readyFixture);
});

test('preserves the versioned API path through Vite', async ({ request }) => {
  const response = await request.get('/api/v1/reference');
  expect(response.status()).toBe(200);
  expect(response.headers()['content-type']).toContain('application/json');
  expect(await response.json()).toMatchObject({ currency: 'RUB', cities: expect.any(Array) });
});
