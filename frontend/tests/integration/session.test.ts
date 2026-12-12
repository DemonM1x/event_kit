import { QueryClient } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Session } from '@/api/session';
import { unwrap, ApiError } from '@/api/errors';
import { server } from '../mocks/server';
import loginFixture from '../../../contracts/examples/login/response.json';
import userFixture from '../../../contracts/examples/getMe/response.json';
import csrfFixture from '../../../contracts/examples/getCsrf/response.json';

const base = 'http://localhost:5173/api/v1';
const config = { api_base_url: '/api/v1' } as const;
const lock = <T>(task: () => Promise<T>) => task();
const credentials = { email: userFixture.email, password: 'valid-password' };
const error = (code: string, status: number) =>
  HttpResponse.json(
    {
      error: {
        code,
        message: 'Test error',
        request_id: 'test-request-id',
        details: [],
      },
    },
    { status },
  );

function createSession(locks: typeof lock | null = lock) {
  const cache = new QueryClient();
  const session = new Session(cache, config, undefined, locks);
  return { cache, session };
}

describe('session and typed API transport', () => {
  beforeEach(() => {
    server.use(
      http.get(`${base}/auth/csrf`, () => HttpResponse.json(csrfFixture)),
      http.post(`${base}/auth/login`, ({ request }) => {
        expect(request.headers.get('X-CSRF-Token')).toBe(csrfFixture.csrf_token);
        return HttpResponse.json(loginFixture);
      }),
      http.post(`${base}/auth/refresh`, () => error('UNAUTHENTICATED', 401)),
      http.post(`${base}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
    );
  });
  it('restores a session only once and rebinds CSRF', async () => {
    const requests: string[] = [];
    server.use(
      http.get(`${base}/auth/csrf`, () => {
        requests.push('csrf');
        return HttpResponse.json(csrfFixture);
      }),
      http.post(`${base}/auth/refresh`, () => {
        requests.push('refresh');
        return HttpResponse.json(loginFixture);
      }),
    );
    const { session } = createSession();
    await Promise.all([session.start(), session.start()]);
    expect(requests).toEqual(['csrf', 'refresh', 'csrf']);
    expect(session.getSnapshot()).toEqual({ status: 'authenticated', user: userFixture });
    expect(JSON.stringify(session.getSnapshot())).not.toContain(loginFixture.access_token);
  });
  it('coalesces concurrent protected 401s into one refresh and retries each once', async () => {
    const { session } = createSession();
    await session.start();
    await session.login(credentials);
    let rotations = 0;
    const authorizations: (string | null)[] = [];
    server.use(
      http.post(`${base}/auth/refresh`, () => {
        rotations++;
        return HttpResponse.json({ ...loginFixture, access_token: 'rotated' });
      }),
      http.get(`${base}/me`, ({ request }) => {
        const token = request.headers.get('Authorization');
        authorizations.push(token);
        return token === 'Bearer rotated'
          ? HttpResponse.json(userFixture)
          : error('UNAUTHENTICATED', 401);
      }),
    );
    const results = await Promise.all([
      session.api.GET('/api/v1/me'),
      session.api.GET('/api/v1/me'),
    ]);
    expect(results.map(unwrap)).toEqual([userFixture, userFixture]);
    expect(rotations).toBe(1);
    expect(authorizations.filter((value) => value === 'Bearer rotated')).toHaveLength(2);
    expect(authorizations).toHaveLength(4);
  });
  it('preserves mutation body and headers when retrying after rotation', async () => {
    const { session } = createSession();
    await session.login(credentials);
    const bodies: unknown[] = [];
    const keys: (string | null)[] = [];
    server.use(
      http.post(`${base}/auth/refresh`, () =>
        HttpResponse.json({ ...loginFixture, access_token: 'rotated' }),
      ),
      http.patch(`${base}/me`, async ({ request }) => {
        bodies.push(await request.json());
        keys.push(request.headers.get('Idempotency-Key'));
        return request.headers.get('Authorization') === 'Bearer rotated'
          ? HttpResponse.json({ ...userFixture, name: 'Новое имя' })
          : error('UNAUTHENTICATED', 401);
      }),
    );
    const result = await session.api.PATCH('/api/v1/me', {
      body: { name: 'Новое имя' },
      headers: { 'Idempotency-Key': 'test-key' },
    });
    expect(unwrap(result).name).toBe('Новое имя');
    expect(bodies).toEqual([{ name: 'Новое имя' }, { name: 'Новое имя' }]);
    expect(keys).toEqual(['test-key', 'test-key']);
  });
  it('never retries a protected 403', async () => {
    const { session } = createSession();
    await session.login(credentials);
    const refresh = vi.fn(() => HttpResponse.json(loginFixture));
    server.use(
      http.post(`${base}/auth/refresh`, refresh),
      http.get(`${base}/me`, () => error('FORBIDDEN', 403)),
    );
    const result = await session.api.GET('/api/v1/me');
    expect(result.response.status).toBe(403);
    expect(refresh).not.toHaveBeenCalled();
  });
  it('clears private cache when refresh is rejected', async () => {
    const { session, cache } = createSession();
    await session.login(credentials);
    cache.setQueryData(['private'], { id: 'secret' });
    server.use(http.get(`${base}/me`, () => error('UNAUTHENTICATED', 401)));
    expect((await session.api.GET('/api/v1/me')).response.status).toBe(401);
    expect(session.getSnapshot().status).toBe('anonymous');
    expect(cache.getQueryData(['private'])).toBeUndefined();
  });
  it('stops after the second protected 401', async () => {
    const { session } = createSession();
    await session.login(credentials);
    const refresh = vi.fn(() => HttpResponse.json({ ...loginFixture, access_token: 'rotated' }));
    const get = vi.fn(() => error('UNAUTHENTICATED', 401));
    server.use(http.post(`${base}/auth/refresh`, refresh), http.get(`${base}/me`, get));
    expect((await session.api.GET('/api/v1/me')).response.status).toBe(401);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledTimes(2);
    expect(session.getSnapshot().status).toBe('anonymous');
  });
  it('retries CSRF_FAILED once, fetching a fresh token before retrying', async () => {
    const { session } = createSession();
    let csrf = 0;
    let logins = 0;
    server.use(
      http.get(`${base}/auth/csrf`, () => HttpResponse.json({ csrf_token: `csrf-${++csrf}` })),
      http.post(`${base}/auth/login`, ({ request }) => {
        logins++;
        expect(request.headers.get('X-CSRF-Token')).toBe(`csrf-${logins}`);
        return logins === 1 ? error('CSRF_FAILED', 403) : HttpResponse.json(loginFixture);
      }),
    );
    await session.login(credentials);
    expect(logins).toBe(2);
    expect(csrf).toBe(3);
  });
  it('does not silently refresh without Web Locks', async () => {
    const { session } = createSession(null);
    const refresh = vi.fn(() => HttpResponse.json(loginFixture));
    server.use(
      http.post(`${base}/auth/refresh`, refresh),
      http.get(`${base}/me`, () => error('UNAUTHENTICATED', 401)),
    );
    await session.start();
    await session.login(credentials);
    await session.api.GET('/api/v1/me');
    expect(refresh).not.toHaveBeenCalled();
    expect(session.getSnapshot().status).toBe('anonymous');
  });
  it('does not replay a protected request under a different user after cross-tab account change', async () => {
    const { session, cache } = createSession();
    await session.login(credentials);
    cache.setQueryData(['private'], 'old-account-data');
    const get = vi.fn(() => error('UNAUTHENTICATED', 401));
    server.use(
      http.get(`${base}/me`, get),
      http.post(`${base}/auth/refresh`, () =>
        HttpResponse.json({
          ...loginFixture,
          access_token: 'other-token',
          user: { ...userFixture, id: '10000000-0000-4000-8000-000000000003' },
        }),
      ),
    );
    await expect(session.api.GET('/api/v1/me')).rejects.toMatchObject({ name: 'AbortError' });
    expect(get).toHaveBeenCalledTimes(1);
    expect(cache.getQueryData(['private'])).toBeUndefined();
  });
  it('serializes auth calls across two sessions using the same lock', async () => {
    let tail: Promise<unknown> = Promise.resolve();
    const sharedLock = <T>(task: () => Promise<T>): Promise<T> => {
      const next = tail.then(task);
      tail = next.catch(() => undefined);
      return next;
    };
    const requests: string[] = [];
    let nextToken = 0;
    server.use(
      http.get(`${base}/auth/csrf`, () => {
        requests.push('csrf');
        return HttpResponse.json(csrfFixture);
      }),
      http.post(`${base}/auth/refresh`, () => {
        requests.push('refresh');
        return HttpResponse.json({ ...loginFixture, access_token: `token-${++nextToken}` });
      }),
    );
    const a = createSession(sharedLock).session;
    const b = createSession(sharedLock).session;
    await Promise.all([a.start(), b.start()]);
    expect(requests).toEqual(['csrf', 'refresh', 'csrf', 'csrf', 'refresh', 'csrf']);
    expect(a.getSnapshot().status).toBe('authenticated');
    expect(b.getSnapshot().status).toBe('authenticated');
  });
  it('does not refresh or retry wrong login credentials', async () => {
    const { session } = createSession();
    await session.start();
    const refresh = vi.fn(() => HttpResponse.json(loginFixture));
    const login = vi.fn(() => error('INVALID_CREDENTIALS', 401));
    server.use(http.post(`${base}/auth/refresh`, refresh), http.post(`${base}/auth/login`, login));
    await expect(session.login(credentials)).rejects.toMatchObject({
      status: 401,
      code: 'INVALID_CREDENTIALS',
    });
    expect(login).toHaveBeenCalledTimes(1);
    expect(refresh).not.toHaveBeenCalled();
  });
  it('reports an unavailable server rather than silently treating a failed bootstrap as logout', async () => {
    const { session } = createSession();
    server.use(http.post(`${base}/auth/refresh`, () => error('SERVICE_UNAVAILABLE', 503)));
    await session.start();
    expect(session.getSnapshot().status).toBe('unavailable');
    server.use(http.post(`${base}/auth/refresh`, () => HttpResponse.json(loginFixture)));
    await session.retrySession();
    expect(session.getSnapshot().status).toBe('authenticated');
  });
  it('does not send Bearer on public catalog calls', async () => {
    const { session } = createSession();
    await session.login(credentials);
    server.use(
      http.get(`${base}/reference`, ({ request }) => {
        expect(request.headers.get('Authorization')).toBeNull();
        return error('SERVICE_UNAVAILABLE', 503);
      }),
    );
    expect((await session.api.GET('/api/v1/reference')).response.status).toBe(503);
  });
  it('logs out after a 204 and clears private query cache', async () => {
    const { session, cache } = createSession();
    await session.login(credentials);
    cache.setQueryData(['private'], 1);
    await session.logout();
    expect(session.getSnapshot().status).toBe('anonymous');
    expect(cache.getQueryData(['private'])).toBeUndefined();
  });
  it('reports server failure instead of pretending logout succeeded', async () => {
    const { session } = createSession();
    await session.login(credentials);
    server.use(http.post(`${base}/auth/logout`, () => error('SERVICE_UNAVAILABLE', 503)));
    await expect(session.logout()).rejects.toMatchObject({
      status: 503,
      code: 'SERVICE_UNAVAILABLE',
    });
    expect(session.getSnapshot().status).toBe('authenticated');
  });
  it('preserves the error envelope and request identifier', () => {
    const failure = new ApiError(422, {
      error: {
        code: 'VALIDATION_ERROR',
        message: 'Invalid',
        request_id: 'id',
        details: [{ field: 'name', code: 'invalid', message: 'Check name' }],
      },
    });
    expect(failure.requestId).toBe('id');
    expect(failure.details[0]?.field).toBe('name');
  });
});
