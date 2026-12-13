import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { AppRoutes } from '@/app/router';
import { Session } from '@/api/session';
import { SessionContext } from '@/features/auth/context';
import { localDateTime, cityInstant } from '@/features/events/utils/time';
import type { EventRead, EventWrite } from '@/features/events/utils/form';
import eventFixture from '../../../contracts/examples/getEvent/response.json';
import reference from '../../../contracts/examples/getReference/response.json';
import csrf from '../../../contracts/examples/getCsrf/response.json';
import login from '../../../contracts/examples/login/response.json';
import account from '../../../contracts/examples/register/response.json';
import conflict from '../../../contracts/examples/updateEvent/error.json';
import { server } from '../mocks/server';

const base = 'http://localhost:5173/api/v1';
const event = eventFixture as EventRead;
const futureLocal = () =>
  localDateTime(new Date(Date.now() + 86400000 * 3).toISOString(), 'Europe/Moscow');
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
    http.get(`${base}/events`, () =>
      HttpResponse.json({ items: [event], limit: 12, offset: 0, total: 1 }),
    ),
    http.get(`${base}/events/${event.id}`, () => HttpResponse.json(event)),
  );
});
describe('F4 event integration', () => {
  it('redirects guests to login', async () => {
    await renderAt('/customer/events/new');
    expect(await screen.findByRole('heading', { name: 'Вход в EventKit' })).toBeVisible();
  });
  it('does not expose customer events to sellers', async () => {
    await renderAt('/customer/events', 'seller');
    expect(await screen.findByRole('heading', { name: 'Кабинет поставщика' })).toBeVisible();
  });
  it('loads the list with authorization and opens event details', async () => {
    server.use(
      http.get(`${base}/events`, ({ request }) => {
        expect(request.headers.get('Authorization')).toBe(`Bearer ${login.access_token}`);
        return HttpResponse.json({ items: [event], limit: 12, offset: 0, total: 1 });
      }),
    );
    await renderAt('/customer/events', 'customer');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('link', { name: `Подробнее: ${event.title}` }));
    expect(await screen.findByRole('heading', { name: event.title })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Редактировать' })).toBeVisible();
  });
  it('shows the empty list', async () => {
    server.use(
      http.get(`${base}/events`, () =>
        HttpResponse.json({ items: [], limit: 12, offset: 0, total: 0 }),
      ),
    );
    await renderAt('/customer/events', 'customer');
    expect(await screen.findByRole('heading', { name: 'Пока нет мероприятий' })).toBeVisible();
  });
  it('validates the first step before navigating', async () => {
    await renderAt('/customer/events/new', 'customer');
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Продолжить' }));
    expect(await screen.findByText('Введите минимум 2 символа.')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Расскажите о событии' })).toBeVisible();
  });
  it('creates an event from all steps using UTC and exact minor units', async () => {
    const start = futureLocal();
    let sent: EventWrite | undefined;
    server.use(
      http.post(`${base}/events`, async ({ request }) => {
        expect(request.headers.get('Authorization')).toBe(`Bearer ${login.access_token}`);
        sent = (await request.json()) as EventWrite;
        return HttpResponse.json({ ...event, ...sent }, { status: 201 });
      }),
      http.get(`${base}/events/${event.id}`, () => HttpResponse.json({ ...event, ...sent })),
    );
    await renderAt('/customer/events/new', 'customer');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Название мероприятия'), 'F4 конференция');
    const city = reference.cities[0];
    if (!city) throw new Error('Reference cities are missing');
    await user.selectOptions(screen.getByLabelText('Город'), city.id);
    await user.selectOptions(screen.getByLabelText('Тип мероприятия'), 'conference');
    expect(screen.queryByRole('option', { name: 'Банкет' })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Формат события'), 'talks');
    await user.click(screen.getByRole('button', { name: 'Продолжить' }));
    fireEvent.change(screen.getByLabelText('Дата и время начала'), { target: { value: start } });
    await user.type(screen.getByLabelText('Количество гостей'), '70');
    await user.type(screen.getByLabelText('Бюджет, ₽'), '150000.05');
    await user.click(screen.getByRole('button', { name: 'Продолжить' }));
    await user.selectOptions(screen.getByLabelText('Wi-Fi'), 'required');
    await user.click(screen.getByRole('button', { name: 'Продолжить' }));
    expect(screen.getByText('Обязательно')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Создать мероприятие' }));
    await waitFor(() => expect(sent?.budget_minor).toBe(15000005));
    expect(sent?.starts_at).toBe(cityInstant(start, 'Europe/Moscow'));
    expect(sent?.requirements).toEqual([{ code: 'wifi', priority: 'required' }]);
    expect(await screen.findByRole('heading', { name: 'Параметры мероприятия' })).toBeVisible();
  });
  it('edits with the pinned If-Match version', async () => {
    let saved = event;
    server.use(
      http.get(`${base}/events/${event.id}`, () => HttpResponse.json(saved)),
      http.patch(`${base}/events/${event.id}`, async ({ request }) => {
        expect(request.headers.get('If-Match')).toBe(`"${event.version}"`);
        const body = (await request.json()) as EventWrite;
        saved = { ...saved, ...body, version: event.version + 1 };
        return HttpResponse.json(saved);
      }),
    );
    await renderAt(`/customer/events/${event.id}/edit`, 'customer');
    const user = userEvent.setup();
    const title = await screen.findByLabelText('Название мероприятия');
    await user.clear(title);
    await user.type(title, 'Новое название');
    for (let i = 0; i < 3; i++)
      await user.click(screen.getByRole('button', { name: 'Продолжить' }));
    await user.click(screen.getByRole('button', { name: 'Сохранить изменения' }));
    expect(await screen.findByRole('heading', { name: 'Параметры мероприятия' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Новое название' })).toBeVisible();
    expect(saved.version).toBe(event.version + 1);
  });
  it('keeps unsaved changes on conflict and explicitly reloads fresh data', async () => {
    let current = event;
    server.use(
      http.get(`${base}/events/${event.id}`, () => HttpResponse.json(current)),
      http.patch(`${base}/events/${event.id}`, () => {
        current = { ...event, title: 'Версия сервера', version: event.version + 1 };
        return HttpResponse.json(conflict, { status: 409 });
      }),
    );
    await renderAt(`/customer/events/${event.id}/edit`, 'customer');
    const user = userEvent.setup();
    const title = await screen.findByLabelText('Название мероприятия');
    await user.clear(title);
    await user.type(title, 'Мои правки');
    for (let i = 0; i < 3; i++)
      await user.click(screen.getByRole('button', { name: 'Продолжить' }));
    await user.click(screen.getByRole('button', { name: 'Сохранить изменения' }));
    expect(
      await screen.findByRole('button', { name: 'Загрузить актуальную версию (сбросить правки)' }),
    ).toBeEnabled();
    expect(screen.getByRole('heading', { name: 'Мои правки' })).toBeVisible();
    await user.click(
      screen.getByRole('button', { name: 'Загрузить актуальную версию (сбросить правки)' }),
    );
    await waitFor(() =>
      expect(screen.getByLabelText('Название мероприятия')).toHaveValue('Версия сервера'),
    );
  });
});
