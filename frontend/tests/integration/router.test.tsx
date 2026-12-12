import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { AppRoutes } from '@/app/router';
import { Session } from '@/api/session';
import { SessionContext } from '@/features/auth/context';
import loginFixture from '../../../contracts/examples/login/response.json';
import csrfFixture from '../../../contracts/examples/getCsrf/response.json';
import userFixture from '../../../contracts/examples/register/response.json';
import { server } from '../mocks/server';

const base = 'http://localhost:5173/api/v1';
const config = { api_base_url: '/api/v1' } as const;
async function renderAt(path: string, role?: 'customer' | 'seller') {
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const session = new Session(cache, config, undefined, null);
  await session.start();
  if (role) {
    server.use(
      http.get(`${base}/auth/csrf`, () => HttpResponse.json(csrfFixture)),
      http.post(`${base}/auth/login`, () =>
        HttpResponse.json({ ...loginFixture, user: { ...userFixture, role } }),
      ),
    );
    await session.login({ email: userFixture.email, password: 'valid-password' });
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
  return session;
}

describe('public routing and F1 auth', () => {
  it('renders the home page', async () => {
    await renderAt('/');
    expect(
      screen.getByRole('heading', { name: 'Соберите мероприятие в одном месте' }),
    ).toBeVisible();
  });
  it('renders a 404 and permits navigation back to home', async () => {
    await renderAt('/missing');
    expect(screen.getByRole('heading', { name: 'Страница не найдена' })).toBeVisible();
    await userEvent.setup().click(screen.getByRole('link', { name: 'На главную' }));
    expect(
      screen.getByRole('heading', { name: 'Соберите мероприятие в одном месте' }),
    ).toBeVisible();
  });
  it('redirects guests from protected pages to login', async () => {
    await renderAt('/profile');
    expect(await screen.findByRole('heading', { name: 'Вход в EventKit' })).toBeVisible();
  });
  it('prevents a customer from opening the seller cabinet', async () => {
    await renderAt('/seller', 'customer');
    expect(await screen.findByRole('heading', { name: 'Кабинет заказчика' })).toBeVisible();
  });
  it('prevents a seller from opening the customer cabinet', async () => {
    await renderAt('/customer', 'seller');
    expect(await screen.findByRole('heading', { name: 'Кабинет поставщика' })).toBeVisible();
  });
  it('submits registration with normalized email and redirects to login without a session', async () => {
    server.use(
      http.get(`${base}/auth/csrf`, () => HttpResponse.json(csrfFixture)),
      http.post(`${base}/auth/register`, async ({ request }) => {
        expect(await request.json()).toEqual({
          name: 'Ирина Пример',
          email: 'irina@example.com',
          password: 'valid-password',
          role: 'seller',
        });
        expect(request.headers.get('X-CSRF-Token')).toBe(csrfFixture.csrf_token);
        return HttpResponse.json({ ...userFixture, role: 'seller' }, { status: 201 });
      }),
    );
    const session = await renderAt('/register');
    const user = userEvent.setup();
    await user.type(screen.getByLabelText('Имя'), 'Ирина Пример');
    await user.type(screen.getByLabelText('Электронная почта'), 'IRINA@EXAMPLE.COM');
    await user.type(screen.getByLabelText('Пароль', { exact: true }), 'valid-password');
    await user.selectOptions(screen.getByLabelText('Тип аккаунта'), 'seller');
    await user.click(screen.getByRole('button', { name: 'Создать аккаунт' }));
    expect(await screen.findByText('Аккаунт создан. Теперь войдите.')).toBeVisible();
    expect(session.getSnapshot().status).toBe('anonymous');
  });
  it('blocks invalid registration before making an HTTP request', async () => {
    await renderAt('/register');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Создать аккаунт' }));
    expect(await screen.findByText('Введите корректную почту')).toBeVisible();
    expect(screen.getByText('От 12 до 128 символов')).toBeVisible();
  });
});
