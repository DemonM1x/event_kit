import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { AppRoutes } from '@/app/router';
import { Session } from '@/api/session';
import { SessionContext } from '@/features/auth/context';
import type { EventRead } from '@/features/events/utils/form';
import type { Bundle, Candidate, Run } from '@/features/recommendations/utils/model';
import eventFixture from '../../../contracts/examples/getEvent/response.json';
import candidatesFixture from '../../../contracts/examples/listVenueCandidates/response.json';
import runFixture from '../../../contracts/examples/getRecommendationRun/response.json';
import csrf from '../../../contracts/examples/getCsrf/response.json';
import login from '../../../contracts/examples/login/response.json';
import account from '../../../contracts/examples/register/response.json';
import { server } from '../mocks/server';

const base = 'http://localhost:5173/api/v1';
const event: EventRead = {
  ...(eventFixture as EventRead),
  starts_at: new Date(Date.now() + 86400000 * 7).toISOString(),
  ends_at: new Date(Date.now() + 86400000 * 7 + 3600000 * 8).toISOString(),
};
const candidate = candidatesFixture.items[0] as Candidate;
const run: Run = {
  ...(runFixture as Run),
  event_id: event.id,
  event_version: event.version,
  created_at: new Date().toISOString(),
  expires_at: new Date(Date.now() + 1800000).toISOString(),
};
const bundle: Bundle = {
  id: '10000000-0000-4000-8000-000000000099',
  venue_id: candidate.venue.id,
  strategy: 'cheapest',
  score: 86,
  total_minor: 8000000,
  budget_reserve_minor: 17000000,
  supplier_count: 1,
  availability: 'unknown',
  requirements: candidate.missing_requirements.map((req) => ({
    ...req,
    priority: 'optional' as const,
  })),
  unfulfilled_optional: [{ code: 'microphone', quantity: 1 }],
  explanations: ['Наличие требует подтверждения поставщиком'],
  lines: [
    {
      listing_type: 'venue',
      listing_id: candidate.venue.id,
      company_id: candidate.venue.company.id,
      title: candidate.venue.title,
      quantity: 1,
      price_unit: 'day',
      unit_price_minor: 8000000,
      billing_units: 1,
      delivery_minor: 0,
      total_minor: 8000000,
      coverage: candidate.venue.included_items,
      availability: 'unknown',
    },
  ],
};
const successRun: Run = {
  ...run,
  status: 'ok',
  bundles: [
    bundle,
    {
      ...bundle,
      id: '10000000-0000-4000-8000-000000000098',
      strategy: 'balanced',
      score: 90,
      venue_id: '10000000-0000-4000-8000-000000000097',
      lines: bundle.lines.map((line) => ({
        ...line,
        listing_id: '10000000-0000-4000-8000-000000000097',
        title: 'Вторая площадка',
      })),
    },
  ],
  diagnostics: { eligible_venues: 1, reason_codes: ['AVAILABILITY_UNKNOWN'] },
};
const root = `/customer/events/${event.id}`;
const endpoint = `${base}/events/${event.id}`;
async function renderAt(path: string, role?: 'customer' | 'seller') {
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const session = new Session(cache, { api_base_url: '/api/v1' }, undefined, null);
  await session.start();
  if (role) {
    server.use(
      http.get(`${base}/auth/csrf`, () => HttpResponse.json(csrf)),
      http.post(`${base}/auth/login`, () =>
        HttpResponse.json({ ...login, user: { ...account, role } }),
      ),
    );
    await session.login({ email: account.email, password: 'valid-password' });
  }
  render(
    <QueryClientProvider client={cache}>
      <SessionContext.Provider value={session}>
        <MemoryRouter initialEntries={[path]}>
          <AppRoutes />
        </MemoryRouter>
      </SessionContext.Provider>
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  server.use(
    http.get(endpoint, () => HttpResponse.json(event)),
    http.get(`${endpoint}/venue-candidates`, () => HttpResponse.json(candidatesFixture)),
    http.get(`${endpoint}/recommendation-runs`, () =>
      HttpResponse.json({ items: [run], limit: 12, offset: 0, total: 1 }),
    ),
    http.get(`${endpoint}/recommendation-runs/${run.id}`, () => HttpResponse.json(run)),
  );
});
describe('F6 recommendation integration', () => {
  it('protects customer routes from guests', async () => {
    await renderAt(`${root}/recommendations`);
    expect(await screen.findByRole('heading', { name: 'Вход в EventKit' })).toBeVisible();
  });
  it('protects customer routes from sellers', async () => {
    await renderAt(`${root}/recommendations`, 'seller');
    expect(await screen.findByRole('heading', { name: 'Кабинет поставщика' })).toBeVisible();
  });
  it('shows venue cost and included items, and sends selected venue and UUID', async () => {
    let body: unknown;
    let key: string | null = null;
    server.use(
      http.post(`${endpoint}/recommendation-runs`, async ({ request }) => {
        expect(request.headers.get('Authorization')).toBe(`Bearer ${login.access_token}`);
        key = request.headers.get('Idempotency-Key');
        body = await request.json();
        return HttpResponse.json(run, { status: 201 });
      }),
    );
    await renderAt(`${root}/venues`, 'customer');
    const user = userEvent.setup();
    expect(await screen.findByRole('heading', { name: candidate.venue.title })).toBeVisible();
    await user.click(screen.getByText('Включено в аренду'));
    expect(screen.getByText('Стулья × 100')).toBeVisible();
    await user.click(screen.getByRole('radio', { name: new RegExp(candidate.venue.title) }));
    await user.click(screen.getByRole('button', { name: 'Подобрать комплект' }));
    expect(
      await screen.findByRole('heading', { name: 'Подходящие комплекты не найдены' }),
    ).toBeVisible();
    expect(body).toEqual({ venue_id: candidate.venue.id, max_bundles: 3 });
    expect(key).toMatch(/^[a-f0-9-]{36}$/i);
  });
  it('retries an uncertain failure with exactly the same idempotency key', async () => {
    const keys: (string | null)[] = [];
    const bodies: unknown[] = [];
    server.use(
      http.post(`${endpoint}/recommendation-runs`, async ({ request }) => {
        keys.push(request.headers.get('Idempotency-Key'));
        bodies.push(await request.json());
        return keys.length === 1 ? HttpResponse.error() : HttpResponse.json(run, { status: 201 });
      }),
    );
    await renderAt(`${root}/recommendations`, 'customer');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Подобрать комплект' }));
    await user.click(await screen.findByRole('button', { name: 'Повторить подбор' }));
    expect(await screen.findByRole('heading', { name: 'Результаты подбора' })).toBeVisible();
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBeTruthy();
    expect(keys[0]).toBe(keys[1]);
    expect(bodies).toEqual([
      { venue_id: null, max_bundles: 3 },
      { venue_id: null, max_bundles: 3 },
    ]);
  });
  it('renders no-match as a saved result and exposes diagnostic reasons', async () => {
    await renderAt(`${root}/recommendations/${run.id}`, 'customer');
    expect(
      await screen.findByRole('heading', { name: 'Подходящие комплекты не найдены' }),
    ).toBeVisible();
    expect(screen.getByText('Не удалось подобрать полный совместимый комплект.')).toBeVisible();
  });
  it('compares server estimates and clearly displays unknown availability', async () => {
    server.use(
      http.get(`${endpoint}/recommendation-runs/${run.id}`, () => HttpResponse.json(successRun)),
    );
    await renderAt(`${root}/recommendations/${run.id}`, 'customer');
    expect(await screen.findByRole('heading', { name: 'Сравнение комплектов' })).toBeVisible();
    expect(screen.getAllByText('80 000 ₽').length).toBeGreaterThan(1);
    expect(screen.getAllByText('Требуется подтверждение').length).toBeGreaterThan(1);
    await userEvent.setup().click(screen.getAllByText('Требования и покрытие')[0]!);
    expect(screen.getAllByText('Незакрытые желательные требования')[0]).toBeVisible();
  });
  it('marks historical event versions and expired runs without changing totals', async () => {
    server.use(
      http.get(endpoint, () => HttpResponse.json({ ...event, version: event.version + 1 })),
      http.get(`${endpoint}/recommendation-runs/${run.id}`, () =>
        HttpResponse.json({ ...successRun, expires_at: new Date(Date.now() - 1000).toISOString() }),
      ),
    );
    await renderAt(`${root}/recommendations/${run.id}`, 'customer');
    expect(await screen.findByText('Мероприятие изменено')).toBeVisible();
    expect(screen.getByText(/Это исторический расчёт/)).toBeVisible();
    expect(screen.getAllByText('80 000 ₽').length).toBeGreaterThan(1);
  });
  it('does not claim that a complete solution is impossible when search is limited', async () => {
    server.use(
      http.get(`${endpoint}/recommendation-runs/${run.id}`, () =>
        HttpResponse.json({
          ...run,
          diagnostics: {
            eligible_venues: 1,
            reason_codes: ['NO_COMPATIBLE_OFFERS', 'SEARCH_LIMIT'],
          },
        }),
      ),
    );
    await renderAt(`${root}/recommendations/${run.id}`, 'customer');
    expect(
      await screen.findByRole('heading', { name: 'Не удалось найти комплект в пределах поиска' }),
    ).toBeVisible();
    expect(screen.getByText(/Возможно, существуют другие варианты/)).toBeVisible();
  });
  it('shows expired results even if the event version has not changed', async () => {
    server.use(
      http.get(`${endpoint}/recommendation-runs/${run.id}`, () =>
        HttpResponse.json({ ...run, expires_at: new Date(Date.now() - 1000).toISOString() }),
      ),
    );
    await renderAt(`${root}/recommendations/${run.id}`, 'customer');
    expect(await screen.findByText('Срок действия истёк')).toBeVisible();
    expect(screen.getByText(/Это исторический расчёт/)).toBeVisible();
  });
  it('opens a saved run from paginated history', async () => {
    await renderAt(`${root}/recommendations`, 'customer');
    await userEvent
      .setup()
      .click(await screen.findByRole('link', { name: 'Посмотреть результат' }));
    expect(await screen.findByRole('heading', { name: 'Результаты подбора' })).toBeVisible();
  });
  it('shows a retryable load error rather than a false empty state', async () => {
    server.use(
      http.get(`${endpoint}/venue-candidates`, () => new HttpResponse(null, { status: 503 })),
    );
    await renderAt(`${root}/venues`, 'customer');
    expect(
      await screen.findByRole('heading', { name: 'Не удалось загрузить подбор' }),
    ).toBeVisible();
    server.use(
      http.get(`${endpoint}/venue-candidates`, () => HttpResponse.json(candidatesFixture)),
    );
    await userEvent.setup().click(screen.getByRole('button', { name: 'Повторить' }));
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: candidate.venue.title })).toBeVisible(),
    );
  });
});
