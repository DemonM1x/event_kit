import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { AppRoutes } from '@/app/router';
import { Session } from '@/api/session';
import { SessionContext } from '@/features/auth/context';
import type { EventRead } from '@/features/events/utils/form';
import type { Bundle, Run } from '@/features/recommendations/utils/model';
import type { Inquiry, SellerInquiry } from '@/features/inquiries/model';
import eventFixture from '../../../contracts/examples/getEvent/response.json';
import runFixture from '../../../contracts/examples/getRecommendationRun/response.json';
import inquiryFixture from '../../../contracts/examples/getInquiry/response.json';
import sellerFixture from '../../../contracts/examples/getSellerInquiry/response.json';
import companyFixture from '../../../contracts/examples/getSellerCompany/response.json';
import csrf from '../../../contracts/examples/getCsrf/response.json';
import login from '../../../contracts/examples/login/response.json';
import account from '../../../contracts/examples/register/response.json';
import { server } from '../mocks/server';

const base = 'http://localhost:5173/api/v1';
const inquiry = inquiryFixture as Inquiry;
const seller = sellerFixture as SellerInquiry;
const event: EventRead = {
  ...(eventFixture as EventRead),
  starts_at: new Date(Date.now() + 7 * 86400000).toISOString(),
  ends_at: new Date(Date.now() + 7 * 86400000 + 8 * 3600000).toISOString(),
};
const bundle: Bundle = {
  id: inquiry.bundle_id,
  venue_id: seller.lines[0]!.listing_id,
  strategy: 'balanced',
  score: 90,
  total_minor: inquiry.total_minor,
  budget_reserve_minor: event.budget_minor - inquiry.total_minor,
  supplier_count: 1,
  availability: 'unknown',
  requirements: [],
  unfulfilled_optional: [],
  explanations: [],
  lines: seller.lines,
};
const run: Run = {
  ...(runFixture as Run),
  event_version: event.version,
  status: 'ok',
  bundles: [bundle],
  created_at: new Date().toISOString(),
  expires_at: new Date(Date.now() + 1800000).toISOString(),
};
const eventRoot = `/customer/events/${event.id}`;
const runRoot = `${eventRoot}/recommendations/${run.id}`;
const createRoot = `${runRoot}/bundles/${bundle.id}/inquiry`;
const eventUrl = `${base}/events/${event.id}`;
const inquiryUrl = `${base}/inquiries/${inquiry.id}`;
const sellerUrl = `${base}/seller/inquiries/${seller.id}`;
const customerDetail = `/customer/inquiries/${inquiry.id}`;
const sellerDetail = `/seller/inquiries/${seller.id}`;
const page = <T,>(items: T[], total = items.length) => ({ items, total, offset: 0, limit: 12 });
const failure = (status: number, code: string) =>
  HttpResponse.json(
    { error: { code, message: 'Тестовая ошибка', request_id: 'test', details: [] } },
    { status },
  );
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
    http.get(eventUrl, () => HttpResponse.json(event)),
    http.get(`${base}/events`, () => HttpResponse.json(page([event]))),
    http.get(`${eventUrl}/recommendation-runs/${run.id}`, () => HttpResponse.json(run)),
    http.get(`${base}/inquiries`, () => HttpResponse.json(page([inquiry]))),
    http.get(inquiryUrl, () => HttpResponse.json(inquiry)),
    http.get(`${base}/seller/company`, () => HttpResponse.json(companyFixture)),
    http.get(`${base}/seller/inquiries`, () => HttpResponse.json(page([seller]))),
    http.get(sellerUrl, () => HttpResponse.json(seller)),
  );
});
describe('F7.0 inquiry integration', () => {
  it('protects customer inquiries from guests', async () => {
    await renderAt(customerDetail);
    expect(await screen.findByRole('heading', { name: 'Вход в EventKit' })).toBeVisible();
  });
  it('redirects customers away from seller inquiries', async () => {
    await renderAt(sellerDetail, 'customer');
    expect(await screen.findByRole('heading', { name: 'Кабинет заказчика' })).toBeVisible();
  });
  it('redirects sellers away from the submission route', async () => {
    await renderAt(createRoot, 'seller');
    expect(await screen.findByRole('heading', { name: 'Кабинет поставщика' })).toBeVisible();
  });
  it('opens the actual bundle and sends contact data with an idempotency key', async () => {
    let body: unknown;
    let key: string | null = null;
    server.use(
      http.post(`${eventUrl}/inquiries`, async ({ request }) => {
        expect(request.headers.get('Authorization')).toBe(`Bearer ${login.access_token}`);
        body = await request.json();
        key = request.headers.get('Idempotency-Key');
        return HttpResponse.json(inquiry, { status: 201 });
      }),
    );
    const user = userEvent.setup();
    await renderAt(runRoot, 'customer');
    await user.click(await screen.findByRole('link', { name: 'Выбрать комплект' }));
    await user.type(await screen.findByLabelText('Телефон (необязательно)'), '+79991234567');
    await user.type(screen.getByLabelText('Комментарий (необязательно)'), 'Проверьте наличие');
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(await screen.findByRole('heading', { name: 'Детали заявки' })).toBeVisible();
    expect(body).toEqual({
      run_id: run.id,
      bundle_id: bundle.id,
      contact_name: account.name,
      contact_email: account.email,
      contact_phone: '+79991234567',
      message: 'Проверьте наличие',
    });
    expect(key).toMatch(/^[a-f0-9-]{36}$/i);
  });
  it('retries a lost response using the original key and body', async () => {
    const keys: (string | null)[] = [];
    const bodies: unknown[] = [];
    server.use(
      http.post(`${eventUrl}/inquiries`, async ({ request }) => {
        keys.push(request.headers.get('Idempotency-Key'));
        bodies.push(await request.json());
        return keys.length === 1
          ? HttpResponse.error()
          : HttpResponse.json(inquiry, { status: 201 });
      }),
    );
    await renderAt(createRoot, 'customer');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Отправить заявку' }));
    await user.click(await screen.findByRole('button', { name: 'Повторить отправку' }));
    expect(await screen.findByRole('heading', { name: 'Детали заявки' })).toBeVisible();
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(bodies[1]).toEqual(bodies[0]);
  });
  it('blocks an expired calculation even on a direct creation URL', async () => {
    server.use(
      http.get(`${eventUrl}/recommendation-runs/${run.id}`, () =>
        HttpResponse.json({ ...run, expires_at: new Date(Date.now() - 1000).toISOString() }),
      ),
    );
    await renderAt(createRoot, 'customer');
    expect(await screen.findByRole('button', { name: 'Отправить заявку' })).toBeDisabled();
    expect(screen.getByText(/Подбор больше не актуален/)).toBeVisible();
  });
  it('shows stale recommendation errors and does not navigate away', async () => {
    server.use(http.post(`${eventUrl}/inquiries`, () => failure(409, 'STALE_RECOMMENDATION')));
    await renderAt(createRoot, 'customer');
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Отправить заявку' }));
    expect(await screen.findByText(/Условия или мероприятие изменились/)).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Отправить заявку' })).toBeVisible();
  });
  it('loads customer history and sends the selected status filter', async () => {
    const statuses: (string | null)[] = [];
    server.use(
      http.get(`${base}/inquiries`, ({ request }) => {
        statuses.push(new URL(request.url).searchParams.get('status'));
        return HttpResponse.json(page([inquiry]));
      }),
    );
    await renderAt('/customer/inquiries', 'customer');
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText('Статус заявки'), 'pending');
    await waitFor(() => expect(statuses).toContain('pending'));
    await user.click(await screen.findByRole('link', { name: 'Открыть' }));
    expect(await screen.findByRole('heading', { name: 'Ответы поставщиков' })).toBeVisible();
  });
  it('cancels all pending items using the pinned If-Match header', async () => {
    let version: string | null = null;
    let current = inquiry;
    server.use(
      http.get(inquiryUrl, () => HttpResponse.json(current)),
      http.post(`${inquiryUrl}/cancel`, ({ request }) => {
        version = request.headers.get('If-Match');
        current = {
          ...inquiry,
          status: 'cancelled',
          version: inquiry.version + 1,
          items: inquiry.items.map((item) => ({ ...item, status: 'cancelled' })),
        };
        return HttpResponse.json(current);
      }),
    );
    await renderAt(customerDetail, 'customer');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Отменить заявку' }));
    await user.click(screen.getByRole('button', { name: 'Подтвердить отмену' }));
    expect(await screen.findByText(/Отмена недоступна/)).toBeVisible();
    expect(version).toBe(`"${inquiry.version}"`);
  });
  it('does not offer cancellation if a supplier has accepted', async () => {
    server.use(
      http.get(inquiryUrl, () =>
        HttpResponse.json({
          ...inquiry,
          status: 'partial',
          items: [
            ...inquiry.items,
            {
              ...inquiry.items[0]!,
              id: '10000000-0000-4000-8000-000000000033',
              status: 'accepted',
            },
          ],
        }),
      ),
    );
    await renderAt(customerDetail, 'customer');
    expect(await screen.findByText(/Отмена недоступна/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Отменить заявку' })).not.toBeInTheDocument();
  });
  it('loads seller history and opens its own item', async () => {
    await renderAt('/seller/inquiries', 'seller');
    await userEvent.setup().click(await screen.findByRole('link', { name: 'Открыть' }));
    expect(await screen.findByRole('heading', { name: 'Контакты заказчика' })).toBeVisible();
    expect(screen.getByText(seller.contact_email)).toBeVisible();
  });
  it('requires company registration before showing incoming inquiries', async () => {
    server.use(http.get(`${base}/seller/company`, () => failure(404, 'NOT_FOUND')));
    await renderAt('/seller/inquiries', 'seller');
    expect(await screen.findByRole('heading', { name: 'Сначала создайте компанию' })).toBeVisible();
  });
  it('accepts a seller item using its own version and response message', async () => {
    let version: string | null = null;
    let body: unknown;
    let current = seller;
    server.use(
      http.get(sellerUrl, () => HttpResponse.json(current)),
      http.post(`${sellerUrl}/decision`, async ({ request }) => {
        version = request.headers.get('If-Match');
        body = await request.json();
        current = {
          ...seller,
          status: 'accepted',
          version: seller.version + 1,
          response_message: 'Подтверждаем',
        };
        return HttpResponse.json(current);
      }),
    );
    await renderAt(sellerDetail, 'seller');
    const user = userEvent.setup();
    await user.type(
      await screen.findByLabelText('Комментарий поставщика (необязательно)'),
      'Подтверждаем',
    );
    await user.click(screen.getByRole('button', { name: 'Принять заявку' }));
    await user.click(screen.getByRole('button', { name: 'Подтвердить решение' }));
    expect(await screen.findByText(/Заявка уже обработана/)).toBeVisible();
    expect(version).toBe(`"${seller.version}"`);
    expect(body).toEqual({ status: 'accepted', response_message: 'Подтверждаем' });
  });
  it('rejects a seller item and shows the saved rejection', async () => {
    let body: unknown;
    let current = seller;
    server.use(
      http.get(sellerUrl, () => HttpResponse.json(current)),
      http.post(`${sellerUrl}/decision`, async ({ request }) => {
        body = await request.json();
        current = {
          ...seller,
          status: 'rejected',
          version: seller.version + 1,
          response_message: 'Недоступно',
        };
        return HttpResponse.json(current);
      }),
    );
    await renderAt(sellerDetail, 'seller');
    const user = userEvent.setup();
    await user.type(
      await screen.findByLabelText('Комментарий поставщика (необязательно)'),
      'Недоступно',
    );
    await user.click(screen.getByRole('button', { name: 'Отклонить заявку' }));
    await user.click(screen.getByRole('button', { name: 'Подтвердить решение' }));
    expect(await screen.findByText(/Заявка уже обработана/)).toBeVisible();
    expect(body).toEqual({ status: 'rejected', response_message: 'Недоступно' });
    expect(screen.getByText('Недоступно')).toBeVisible();
  });
  it('uses server-side seller status filters and pagination', async () => {
    const queries: string[] = [];
    server.use(
      http.get(`${base}/seller/inquiries`, ({ request }) => {
        const params = new URL(request.url).searchParams;
        queries.push(`${params.get('status')}:${params.get('offset')}`);
        return HttpResponse.json({
          ...page([seller], 25),
          offset: Number(params.get('offset') ?? 0),
        });
      }),
    );
    await renderAt('/seller/inquiries', 'seller');
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText('Статус заявки'), 'pending');
    await waitFor(() => expect(queries).toContain('pending:0'));
    await user.click(await screen.findByRole('button', { name: 'Далее →' }));
    await waitFor(() => expect(queries).toContain('pending:12'));
    expect(await screen.findByText('Страница 2')).toBeVisible();
  });
  it('keeps the rejection message after a version conflict and blocks stale confirmation', async () => {
    let current = seller;
    server.use(
      http.get(sellerUrl, () => HttpResponse.json(current)),
      http.post(`${sellerUrl}/decision`, () => {
        current = { ...seller, version: seller.version + 1 };
        return failure(409, 'VERSION_CONFLICT');
      }),
    );
    await renderAt(sellerDetail, 'seller');
    const user = userEvent.setup();
    await user.type(
      await screen.findByLabelText('Комментарий поставщика (необязательно)'),
      'Нет свободного времени',
    );
    await user.click(screen.getByRole('button', { name: 'Отклонить заявку' }));
    await user.click(screen.getByRole('button', { name: 'Подтвердить решение' }));
    expect(await screen.findByText(/Статус заявки изменился/)).toBeVisible();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Подтвердить решение' })).toBeDisabled(),
    );
    expect(screen.getByLabelText('Комментарий поставщика (необязательно)')).toHaveValue(
      'Нет свободного времени',
    );
  });
  it('deletes an event after confirmation and handles empty 204', async () => {
    let deleted = false;
    server.use(
      http.delete(eventUrl, () => {
        deleted = true;
        return new HttpResponse(null, { status: 204 });
      }),
      http.get(`${base}/events`, () => HttpResponse.json(page<EventRead>([]))),
    );
    await renderAt(eventRoot, 'customer');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Удалить мероприятие' }));
    expect(deleted).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Подтвердить удаление' }));
    expect(await screen.findByRole('heading', { name: 'Мои мероприятия' })).toBeVisible();
    expect(deleted).toBe(true);
  });
  it('reports the active-inquiry deletion conflict', async () => {
    server.use(http.delete(eventUrl, () => failure(409, 'CONFLICT')));
    await renderAt(eventRoot, 'customer');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Удалить мероприятие' }));
    await user.click(screen.getByRole('button', { name: 'Подтвердить удаление' }));
    expect(
      await screen.findByText('Мероприятие нельзя удалить: есть активные позиции заявок.'),
    ).toBeVisible();
    expect(
      within(screen.getByRole('main')).getByRole('heading', { name: event.title }),
    ).toBeVisible();
  });
});
