import { randomUUID } from 'node:crypto';
import { expect, test, type Page } from '@playwright/test';
import type { components } from '../../src/api/generated/schema';

type S = components['schemas'];
async function account(page: Page, role: 'customer' | 'seller') {
  const email = `f7-${randomUUID()}@example.com`;
  const password = 'EventKit-local-test-123!';
  await page.goto('/register');
  await page.getByLabel('Имя', { exact: true }).fill('Тестовый пользователь F7');
  await page.getByLabel('Электронная почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  await page.getByLabel('Тип аккаунта').selectOption(role);
  await page.getByRole('button', { name: 'Создать аккаунт' }).click();
  await expect(page.getByText('Аккаунт создан. Теперь войдите.')).toBeVisible();
  await page.getByLabel('Электронная почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  const loggedIn = page.waitForResponse(
    (response) => response.url().endsWith('/auth/login') && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  const result = await loggedIn;
  expect(result.status()).toBe(200);
  const login = (await result.json()) as S['AuthResponse'];
  await expect(page).toHaveURL(new RegExp(`/${role}$`));
  return { Authorization: `Bearer ${login.access_token}` };
}

// Real backend + disposable local/test DB, with seeded reference data and requirement rules.
// Seed the catalogue via the actual HTTP API; submit and handle inquiries through UI.
test('F7.0 customer submits a real bundle, seller accepts, customer sees response', async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(120000);
  const sellerContext = await browser.newContext({ baseURL });
  const sellerPage = await sellerContext.newPage();
  try {
    const referenceResult = await page.request.get('/api/v1/reference');
    expect(referenceResult.status()).toBe(200);
    const reference = (await referenceResult.json()) as S['ReferenceRead'];
    const city = reference.cities[0];
    if (!city) throw new Error('Reference cities are missing');
    const sellerHeaders = await account(sellerPage, 'seller');
    const customerHeaders = await account(page, 'customer');
    const post = async <T>(
      owner: Page,
      path: string,
      headers: Record<string, string>,
      data: unknown,
      status = 201,
    ): Promise<T> => {
      const response = await owner.request.post(path, { headers, data });
      expect(response.status(), path).toBe(status);
      return (await response.json()) as T;
    };
    const suffix = randomUUID();
    const starts = Date.now() + 7 * 86400000;
    const startsAt = new Date(starts).toISOString();
    const interval = {
      starts_at: new Date(starts - 2 * 3600000).toISOString(),
      ends_at: new Date(starts + 12 * 3600000).toISOString(),
      status: 'available',
    };
    await post<S['CompanyRead']>(sellerPage, '/api/v1/seller/company', sellerHeaders, {
      name: `Компания F7 ${suffix}`,
      description: 'Тестовая компания',
      contact_email: `supplier-${suffix}@example.com`,
      contact_phone: null,
      city_ids: [city.id],
    });
    const venue = await post<S['VenueRead']>(sellerPage, '/api/v1/seller/venues', sellerHeaders, {
      title: `Конференц-зал F7 ${suffix}`,
      description: 'Тестовый зал',
      city_id: city.id,
      address: 'Тестовая улица 1',
      capacity: 120,
      price_minor: 8000000,
      price_unit: 'day',
      formats: ['talks'],
      included_items: [
        { code: 'chairs', quantity: 100 },
        { code: 'wifi', quantity: 1 },
        { code: 'projector', quantity: 1 },
        { code: 'screen', quantity: 1 },
        { code: 'microphone', quantity: 2 },
        { code: 'sound_system', quantity: 1 },
      ],
      power_watts: 10000,
      external_catering_allowed: true,
      setup_buffer_minutes: 60,
      teardown_buffer_minutes: 60,
    });
    await post<unknown>(
      sellerPage,
      `/api/v1/seller/venues/${venue.id}/availability`,
      sellerHeaders,
      interval,
    );
    await post<S['VenueRead']>(
      sellerPage,
      `/api/v1/seller/venues/${venue.id}/status`,
      { ...sellerHeaders, 'If-Match': `"${venue.version + 1}"` },
      { status: 'published' },
      200,
    );
    for (const offer of [
      {
        title: 'Видеосъёмка F7',
        category: 'av',
        price_minor: 240000,
        price_unit: 'hour',
        code: 'video_recording',
        quantity_available: 10,
      },
      {
        title: 'Кейтеринг F7',
        category: 'catering',
        price_minor: 60000,
        price_unit: 'person',
        code: 'catering',
        quantity_available: 100,
      },
    ]) {
      const created = await post<S['OfferRead']>(
        sellerPage,
        '/api/v1/seller/offers',
        sellerHeaders,
        {
          title: `${offer.title} ${suffix}`,
          description: 'Тестовая услуга',
          kind: 'service',
          category: offer.category,
          city_ids: [city.id],
          price_minor: offer.price_minor,
          price_unit: offer.price_unit,
          quantity_available: offer.quantity_available,
          provides: [{ code: offer.code, quantity: 1 }],
          power_watts: 100,
          delivery_minor: 0,
          setup_minutes: 30,
          teardown_minutes: 30,
        },
      );
      await post<unknown>(
        sellerPage,
        `/api/v1/seller/offers/${created.id}/availability`,
        sellerHeaders,
        interval,
      );
      await post<S['OfferRead']>(
        sellerPage,
        `/api/v1/seller/offers/${created.id}/status`,
        { ...sellerHeaders, 'If-Match': `"${created.version + 1}"` },
        { status: 'published' },
        200,
      );
    }
    const eventBody = {
      title: `Конференция F7 ${suffix}`,
      city_id: city.id,
      event_type: 'conference',
      format: 'talks',
      starts_at: startsAt,
      duration_minutes: 480,
      guests_count: 70,
      budget_minor: 25000000,
      requirements: [
        { code: 'video_recording', priority: 'required' },
        { code: 'catering', priority: 'required' },
      ],
    };
    const event = await post<S['EventRead']>(page, '/api/v1/events', customerHeaders, eventBody);
    const run = await post<S['RecommendationRunRead']>(
      page,
      `/api/v1/events/${event.id}/recommendation-runs`,
      { ...customerHeaders, 'Idempotency-Key': randomUUID() },
      { venue_id: venue.id, max_bundles: 1 },
    );
    expect(run.status).toBe('ok');
    expect(run.bundles).toHaveLength(1);
    const bundle = run.bundles[0]!;
    await page.goto(`/customer/events/${event.id}/recommendations/${run.id}`);
    await page.getByRole('link', { name: 'Выбрать комплект' }).click();
    await page.getByLabel('Комментарий (необязательно)').fill('Подтвердите доступность');
    const sent = page.waitForResponse(
      (response) => response.url().endsWith('/inquiries') && response.request().method() === 'POST',
    );
    await page.getByRole('button', { name: 'Отправить заявку' }).click();
    const submitted = await sent;
    expect(submitted.status()).toBe(201);
    const inquiry = (await submitted.json()) as S['InquiryRead'];
    expect(inquiry.total_minor).toBe(bundle.total_minor);
    await expect(page.getByRole('heading', { name: 'Детали заявки' })).toBeVisible();
    const item = inquiry.items.find((group) =>
      group.lines.some((line) => line.listing_id === venue.id),
    );
    if (!item) throw new Error('Venue supplier item is missing');
    await sellerPage.goto('/seller/inquiries');
    await expect(sellerPage.getByRole('heading', { name: event.title })).toBeVisible();
    await sellerPage.goto(`/seller/inquiries/${item.id}`);
    await sellerPage.getByLabel('Комментарий поставщика (необязательно)').fill('Подтверждаем');
    await sellerPage.getByRole('button', { name: 'Принять заявку' }).click();
    await sellerPage.getByRole('button', { name: 'Подтвердить решение' }).click();
    await expect(
      sellerPage.getByText('Заявка уже обработана. Изменение решения недоступно.'),
    ).toBeVisible();
    await page.getByRole('button', { name: 'Обновить статус' }).click();
    await expect(page.getByText('Подтверждаем')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Отменить заявку' })).toHaveCount(0);
    await page.goto(`/customer/events/${event.id}`);
    await page.getByRole('button', { name: 'Удалить мероприятие' }).click();
    await page.getByRole('button', { name: 'Подтвердить удаление' }).click();
    await expect(
      page.getByText('Мероприятие нельзя удалить: есть активные позиции заявок.'),
    ).toBeVisible();
    const other = await post<S['EventRead']>(page, '/api/v1/events', customerHeaders, {
      ...eventBody,
      title: `Удаляемое мероприятие ${suffix}`,
    });
    await page.goto(`/customer/events/${other.id}`);
    await page.getByRole('button', { name: 'Удалить мероприятие' }).click();
    await page.getByRole('button', { name: 'Подтвердить удаление' }).click();
    await expect(page).toHaveURL(/\/customer\/events$/);
  } finally {
    await sellerContext.close();
  }
});
