import { randomUUID } from 'node:crypto';
import { expect, test } from '@playwright/test';
import type { components } from '../../src/api/generated/schema';

test('F3 public catalog uses the real API, handles an empty database and preserves filters', async ({
  page,
  request,
}) => {
  const response = await request.get('/api/v1/venues?limit=12&offset=0&sort=newest');
  expect(response.status()).toBe(200);
  const data = (await response.json()) as components['schemas']['Page_VenueRead_'];
  await page.goto('/venues');
  await expect(page.getByRole('heading', { name: 'Каталог', exact: true })).toBeVisible();
  await expect(page.getByLabel('Город', { exact: true })).toBeVisible();
  if (data.items.length > 0) {
    const venue = data.items[0];
    if (!venue) throw new Error('Expected at least one venue');
    await page
      .getByRole('link', { name: `Подробнее: ${venue.title}`, exact: true })
      .first()
      .click();
    await expect(page).toHaveURL(new RegExp(`/venues/${venue.id}$`));
    await expect(page.getByRole('heading', { name: venue.title, exact: true })).toBeVisible();
    await page.goto('/venues');
  } else {
    await expect(page.getByRole('heading', { name: 'Ничего не найдено' })).toBeVisible();
  }
  await page.getByLabel('Количество гостей').fill('50');
  await page.getByRole('button', { name: 'Найти', exact: true }).click();
  await expect(page).toHaveURL(/guests_count=50/);
  await page.reload();
  await expect(page.getByLabel('Количество гостей')).toHaveValue('50');
  await page.getByRole('link', { name: 'Услуги', exact: true }).click();
  await expect(page).toHaveURL(/\/offers\?kind=service/);
  await expect(page.getByLabel('Тип предложения')).toHaveValue('service');
  await page.goto('/customer/favorites');
  await expect(page).toHaveURL(/\/login$/);
});

// Run against the disposable development/test stack, never a production database.
test('F3 published venue and customer favorite round trip', async ({
  playwright,
  page,
  baseURL,
}) => {
  test.setTimeout(60_000);
  if (!baseURL) throw new Error('PLAYWRIGHT_BASE_URL is required');
  const origin = new URL(baseURL).origin;
  const seller = await playwright.request.newContext({
    baseURL,
    extraHTTPHeaders: { Origin: origin },
  });
  const suffix = randomUUID();
  const password = 'EventKit-local-test-123!';
  let listing: components['schemas']['VenueRead'] | undefined;
  let token: string | undefined;
  const csrf = async () => {
    const response = await seller.get('/api/v1/auth/csrf');
    expect(response.status()).toBe(200);
    const body = (await response.json()) as { csrf_token: string };
    return { 'X-CSRF-Token': body.csrf_token };
  };
  try {
    const email = `f3-seller-${suffix}@example.com`;
    const registered = await seller.post('/api/v1/auth/register', {
      headers: await csrf(),
      data: { name: 'F3 Тестовый поставщик', email, password, role: 'seller' },
    });
    expect(registered.status()).toBe(201);
    const loggedIn = await seller.post('/api/v1/auth/login', {
      headers: await csrf(),
      data: { email, password },
    });
    expect(loggedIn.status()).toBe(200);
    const auth = (await loggedIn.json()) as components['schemas']['AuthResponse'];
    token = auth.access_token;
    const headers = { Authorization: `Bearer ${token}` };
    const ref = await seller.get('/api/v1/reference');
    expect(ref.status()).toBe(200);
    const reference = (await ref.json()) as components['schemas']['ReferenceRead'];
    const city = reference.cities[0];
    if (!city) throw new Error('Reference cities are missing');
    const company = await seller.post('/api/v1/seller/company', {
      headers,
      data: {
        name: `F3 Тестовая компания ${suffix}`,
        description: 'Временная запись E2E',
        city_ids: [city.id],
        contact_email: email,
        contact_phone: null,
      },
    });
    expect(company.status()).toBe(201);
    const title = `F3 Тестовый зал ${suffix}`;
    const created = await seller.post('/api/v1/seller/venues', {
      headers,
      data: {
        title,
        description: 'Временная запись E2E',
        city_id: city.id,
        address: `${city.name}, Тестовая 1`,
        capacity: 100,
        price_minor: 8000000,
        price_unit: 'day',
        formats: ['talks'],
        included_items: [{ code: 'chairs', quantity: 100 }],
        power_watts: 5000,
        external_catering_allowed: true,
        setup_buffer_minutes: 60,
        teardown_buffer_minutes: 30,
      },
    });
    expect(created.status()).toBe(201);
    listing = (await created.json()) as components['schemas']['VenueRead'];
    const draft = await page.request.get(`/api/v1/venues/${listing.id}`);
    expect(draft.status()).toBe(404);
    const published = await seller.post(`/api/v1/seller/venues/${listing.id}/status`, {
      headers: { ...headers, 'If-Match': `"${listing.version}"` },
      data: { status: 'published' },
    });
    expect(published.status()).toBe(200);
    listing = (await published.json()) as components['schemas']['VenueRead'];
    await page.goto(`/venues?q=${encodeURIComponent(title)}`);
    await expect(page.getByRole('link', { name: `Подробнее: ${title}` })).toBeVisible();
    await page.goto('/register');
    await page.getByLabel('Имя', { exact: true }).fill('F3 Тестовый заказчик');
    const customer = `f3-customer-${suffix}@example.com`;
    await page.getByLabel('Электронная почта').fill(customer);
    await page.getByLabel('Пароль', { exact: true }).fill(password);
    await page.getByLabel('Тип аккаунта').selectOption('customer');
    await page.getByRole('button', { name: 'Создать аккаунт' }).click();
    await expect(page.getByText('Аккаунт создан. Теперь войдите.')).toBeVisible();
    await page.getByLabel('Электронная почта').fill(customer);
    await page.getByLabel('Пароль', { exact: true }).fill(password);
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await expect(page).toHaveURL(/\/customer$/);
    await page.goto(`/venues/${listing.id}`);
    await page.getByRole('button', { name: `Добавить в избранное: ${title}` }).click();
    await expect(
      page.getByRole('button', { name: `Убрать из избранного: ${title}` }),
    ).toBeEnabled();
    await page.goto('/customer/favorites');
    await expect(page.getByRole('link', { name: `Подробнее: ${title}` })).toBeVisible();
    await page.getByRole('button', { name: `Убрать из избранного: ${title}` }).click();
    await expect(
      page.getByRole('heading', { name: 'Пока нет сохранённых площадок' }),
    ).toBeVisible();
  } finally {
    try {
      if (listing && token) {
        const archived = await seller.post(`/api/v1/seller/venues/${listing.id}/status`, {
          headers: { Authorization: `Bearer ${token}`, 'If-Match': `"${listing.version}"` },
          data: { status: 'archived' },
        });
        expect(archived.status()).toBe(200);
      }
    } finally {
      await seller.dispose();
    }
  }
});
