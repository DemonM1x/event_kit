import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { AppRoutes } from '@/app/router';
import { Session } from '@/api/session';
import { SessionContext } from '@/features/auth/context';
import venues from '../../../contracts/examples/listVenues/response.json';
import offers from '../../../contracts/examples/listOffers/response.json';
import venue from '../../../contracts/examples/getVenue/response.json';
import offer from '../../../contracts/examples/getOffer/response.json';
import csrf from '../../../contracts/examples/getCsrf/response.json';
import login from '../../../contracts/examples/login/response.json';
import account from '../../../contracts/examples/register/response.json';
import { server } from '../mocks/server';

const base = 'http://localhost:5173/api/v1';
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
    http.get(`${base}/venues`, () => HttpResponse.json(venues)),
    http.get(`${base}/offers`, () => HttpResponse.json(offers)),
    http.get(`${base}/venues/${venue.id}`, () => HttpResponse.json(venue)),
    http.get(`${base}/offers/${offer.id}`, () => HttpResponse.json(offer)),
    http.get(`${base}/favorites/venues`, () =>
      HttpResponse.json({ ...venues, total: 0, items: [] }),
    ),
  );
});

describe('F3 catalog integration', () => {
  it('shows public data and opens the actual venue detail', async () => {
    await renderAt('/venues');
    expect(await screen.findByRole('link', { name: venue.title, exact: true })).toBeVisible();
    await userEvent.setup().click(screen.getByRole('link', { name: `Подробнее: ${venue.title}` }));
    expect(await screen.findByRole('heading', { name: venue.title })).toBeVisible();
    expect(screen.getByText(venue.address, { exact: true })).toBeVisible();
    expect(screen.getByText('Стулья', { exact: true })).toBeVisible();
    expect(screen.getByText('за день', { exact: true })).toBeVisible();
  });
  it('filters using the actual query contract', async () => {
    let last = new URLSearchParams();
    server.use(
      http.get(`${base}/venues`, ({ request }) => {
        last = new URL(request.url).searchParams;
        return HttpResponse.json(venues);
      }),
    );
    await renderAt('/venues?page=2');
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Поиск по названию'), 'Зал');
    await user.type(screen.getByLabelText('Количество гостей'), '70');
    await user.selectOptions(screen.getByLabelText('Город'), venue.city_id);
    await user.type(screen.getByLabelText('Макс. ставка, ₽'), '80000');
    await user.selectOptions(screen.getByLabelText('Формат события'), 'talks');
    await user.click(screen.getByRole('button', { name: 'Найти', exact: true }));
    await waitFor(() => expect(last.get('q')).toBe('Зал'));
    expect(last.get('offset')).toBe('0');
    expect(last.get('guests_count')).toBe('70');
    expect(last.get('city_id')).toBe(venue.city_id);
    expect(last.get('format')).toBe('talks');
    expect(last.get('max_price_minor')).toBe('8000000');
    expect(last.has('max_price')).toBe(false);
  });
  it('paginates public catalog on the server', async () => {
    let offset = '';
    server.use(
      http.get(`${base}/venues`, ({ request }) => {
        offset = new URL(request.url).searchParams.get('offset') ?? '';
        return HttpResponse.json({ ...venues, limit: 12, offset: Number(offset), total: 24 });
      }),
    );
    await renderAt('/venues');
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Далее →' }));
    await waitFor(() => expect(offset).toBe('12'));
    expect(await screen.findByText('Страница 2 из 2')).toBeVisible();
  });
  it('switches to services using kind and loads offer details', async () => {
    let kind = '';
    server.use(
      http.get(`${base}/offers`, ({ request }) => {
        kind = new URL(request.url).searchParams.get('kind') ?? '';
        return HttpResponse.json({ ...offers, items: [{ ...offer, kind: 'service' }] });
      }),
    );
    server.use(
      http.get(`${base}/offers/${offer.id}`, () =>
        HttpResponse.json({ ...offer, kind: 'service' }),
      ),
    );
    await renderAt('/venues');
    await userEvent.setup().click(screen.getByRole('link', { name: 'Услуги', exact: true }));
    await waitFor(() => expect(kind).toBe('service'));
    await userEvent
      .setup()
      .click(await screen.findByRole('link', { name: `Подробнее: ${offer.title}` }));
    expect(await screen.findByRole('heading', { name: offer.title })).toBeVisible();
    expect(screen.getByText('за единицу', { exact: true })).toBeVisible();
    expect(screen.queryByRole('button', { name: /избранное/i })).not.toBeInTheDocument();
  });
  it('renders empty results and permits resetting the filters', async () => {
    server.use(
      http.get(`${base}/venues`, () => HttpResponse.json({ ...venues, items: [], total: 0 })),
    );
    await renderAt('/venues?q=missing');
    expect(await screen.findByRole('heading', { name: 'Ничего не найдено' })).toBeVisible();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Сбросить фильтры' }));
    expect(await screen.findByLabelText('Поиск по названию')).toHaveValue('');
  });
  it('recovers from a backend error on retry', async () => {
    let attempts = 0;
    server.use(
      http.get(`${base}/venues`, () =>
        ++attempts === 1 ? new HttpResponse(null, { status: 503 }) : HttpResponse.json(venues),
      ),
    );
    await renderAt('/venues');
    expect(
      await screen.findByRole('heading', { name: 'Не удалось загрузить данные' }),
    ).toBeVisible();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Повторить', exact: true }));
    expect(await screen.findByRole('link', { name: venue.title, exact: true })).toBeVisible();
  });
  it('handles a missing listing', async () => {
    server.use(
      http.get(`${base}/venues/${venue.id}`, () => new HttpResponse(null, { status: 404 })),
    );
    await renderAt(`/venues/${venue.id}`);
    expect(await screen.findByRole('heading', { name: 'Предложение не найдено' })).toBeVisible();
  });
  it('saves and removes favorites with bearer auth and empty 204 responses', async () => {
    let saved = false;
    const requests: string[] = [];
    server.use(
      http.get(`${base}/favorites/venues`, ({ request }) => {
        expect(request.headers.get('Authorization')).toBe(`Bearer ${login.access_token}`);
        return HttpResponse.json({ ...venues, total: Number(saved), items: saved ? [venue] : [] });
      }),
      http.put(`${base}/favorites/venues/${venue.id}`, ({ request }) => {
        requests.push(request.headers.get('Authorization') ?? '');
        saved = true;
        return new HttpResponse(null, { status: 204 });
      }),
      http.delete(`${base}/favorites/venues/${venue.id}`, ({ request }) => {
        requests.push(request.headers.get('Authorization') ?? '');
        saved = false;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    await renderAt('/venues', 'customer');
    const user = userEvent.setup();
    const add = await screen.findByRole('button', { name: `Добавить в избранное: ${venue.title}` });
    await waitFor(() => expect(add).toBeEnabled());
    await user.click(add);
    expect(
      await screen.findByRole('button', { name: `Убрать из избранного: ${venue.title}` }),
    ).toHaveAttribute('aria-pressed', 'true');
    await user.click(
      within(screen.getByRole('navigation', { name: 'Основная навигация' })).getByRole('link', {
        name: 'Избранное',
      }),
    );
    expect(await screen.findByRole('heading', { name: 'Избранное' })).toBeVisible();
    const remove = await screen.findByRole('button', {
      name: `Убрать из избранного: ${venue.title}`,
    });
    await waitFor(() => expect(remove).toBeEnabled());
    await user.click(remove);
    expect(
      await screen.findByRole('heading', { name: 'Пока нет сохранённых площадок' }),
    ).toBeVisible();
    expect(requests).toEqual([`Bearer ${login.access_token}`, `Bearer ${login.access_token}`]);
  });
  it('redirects guests from favorites and does not request private data', async () => {
    let calls = 0;
    server.use(
      http.get(`${base}/favorites/venues`, () => {
        calls++;
        return HttpResponse.json(venues);
      }),
    );
    await renderAt('/customer/favorites');
    expect(await screen.findByRole('heading', { name: 'Вход в EventKit' })).toBeVisible();
    expect(calls).toBe(0);
  });
  it('redirects sellers from customer favorites', async () => {
    await renderAt('/customer/favorites', 'seller');
    expect(await screen.findByRole('heading', { name: 'Кабинет поставщика' })).toBeVisible();
  });
});
