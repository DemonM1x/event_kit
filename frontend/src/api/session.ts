import createClient from 'openapi-fetch';
import type { QueryClient } from '@tanstack/react-query';
import type { components, paths } from './generated/schema';
import { ApiError, unwrap } from './errors';
import type { AppConfig } from '@/shared/config/config';

type Schemas = components['schemas'];
export type User = Schemas['UserRead'];
export type SessionState =
  | { status: 'loading' | 'anonymous' | 'unavailable'; user: null }
  | { status: 'authenticated'; user: User };

type LockRunner = <T>(task: () => Promise<T>) => Promise<T>;
const LOCK_NAME = 'eventkit-auth-v1';

/** One transport per application. No persistent token or private-data storage. */
export class Session {
  readonly api: ReturnType<typeof createClient<paths>>;
  private state: SessionState = { status: 'loading', user: null };
  private access: string | null = null;
  private csrf: string | null = null;
  private epoch = 0;
  private listeners = new Set<() => void>();
  private queue: Promise<unknown> = Promise.resolve();
  private refreshTask: Promise<boolean> | null = null;
  private startup: Promise<void> | null = null;
  private channel: BroadcastChannel | null = null;
  private readonly origin: string;
  private readonly lock: LockRunner | null;

  constructor(
    private readonly cache: QueryClient,
    config: AppConfig,
    private readonly network: typeof fetch = (request, init) => fetch(request, init),
    lock?: LockRunner | null,
  ) {
    this.origin = window.location.origin;
    this.lock =
      lock === undefined
        ? navigator.locks && window.isSecureContext
          ? async (task) => await navigator.locks.request(LOCK_NAME, task)
          : null
        : lock;
    const base = new URL(config.api_base_url, this.origin);
    this.api = createClient<paths>({
      // Generated paths already contain /api/v1. Do not duplicate the prefix.
      baseUrl: base.origin,
      credentials: 'same-origin',
      redirect: 'error',
      fetch: (request) => this.transport(request),
    });
  }

  getSnapshot = (): SessionState => this.state;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  get supportsRefresh() {
    return this.lock !== null;
  }

  connect = () => {
    if (typeof BroadcastChannel === 'undefined') return () => {};
    const channel = new BroadcastChannel(LOCK_NAME);
    this.channel = channel;
    channel.onmessage = (event: MessageEvent<unknown>) => {
      if (event.data === 'logout') this.reset('anonymous');
    };
    return () => {
      channel.close();
      if (this.channel === channel) this.channel = null;
    };
  };

  private publish(state: SessionState) {
    this.state = state;
    for (const listener of this.listeners) listener();
  }

  private clearCache() {
    void this.cache.cancelQueries();
    this.cache.clear();
  }

  private reset(status: 'anonymous' | 'unavailable') {
    this.epoch++;
    this.access = null;
    this.csrf = null;
    this.clearCache();
    this.publish({ status, user: null });
  }

  private checkEpoch(epoch: number) {
    if (epoch !== this.epoch) throw new DOMException('Session changed', 'AbortError');
  }

  private exclusive<T>(task: () => Promise<T>): Promise<T> {
    const next = this.queue.then(() => (this.lock ? this.lock(task) : task()));
    this.queue = next.catch(() => undefined);
    return next;
  }

  private async getCsrf() {
    const data = unwrap(await this.api.GET('/api/v1/auth/csrf'));
    this.csrf = data.csrf_token;
    return this.csrf;
  }

  private async cookieAction<T>(action: (headers: { 'X-CSRF-Token': string }) => Promise<T>) {
    // Always read inside the same lock as the mutation, including the single CSRF retry.
    const attempt = async () => action({ 'X-CSRF-Token': await this.getCsrf() });
    try {
      return await attempt();
    } catch (error) {
      if (error instanceof ApiError && error.status === 403 && error.code === 'CSRF_FAILED')
        return attempt();
      throw error;
    }
  }

  private async acceptGrant(grant: Schemas['AuthResponse'], epoch: number) {
    this.checkEpoch(epoch);
    // Refresh cookie may already have rotated. Rebind CSRF before publishing session.
    this.csrf = null;
    await this.getCsrf();
    this.checkEpoch(epoch);
    if (this.state.user && this.state.user.id !== grant.user.id) {
      this.epoch++;
      this.clearCache();
    }
    this.access = grant.access_token;
    this.publish({ status: 'authenticated', user: grant.user });
  }

  private refresh(): Promise<boolean> {
    if (this.refreshTask) return this.refreshTask;
    if (!this.lock) {
      this.reset('anonymous');
      return Promise.resolve(false);
    }
    const epoch = this.epoch;
    const task = this.exclusive(async () => {
      this.checkEpoch(epoch);
      try {
        const grant = await this.cookieAction(async (headers) =>
          unwrap(
            await this.api.POST('/api/v1/auth/refresh', {
              params: { header: { Origin: this.origin } },
              headers,
            }),
          ),
        );
        await this.acceptGrant(grant, epoch);
        return true;
      } catch (error) {
        if (epoch !== this.epoch) return false;
        if (error instanceof ApiError && error.status === 401) {
          this.reset('anonymous');
          return false;
        }
        this.reset('unavailable');
        throw error;
      }
    });
    this.refreshTask = task.finally(() => {
      this.refreshTask = null;
    });
    return this.refreshTask;
  }

  start = (): Promise<void> => {
    if (!this.startup) {
      this.startup = this.refresh()
        .then(() => undefined)
        .catch(() => undefined);
    }
    return this.startup;
  };

  retrySession = async () => {
    this.publish({ status: 'loading', user: null });
    try {
      await this.refresh();
    } catch {
      /* state already set to unavailable */
    }
  };

  login = (body: Schemas['LoginRequest']) =>
    this.exclusive(async () => {
      const epoch = this.epoch;
      const grant = await this.cookieAction(async (headers) =>
        unwrap(
          await this.api.POST('/api/v1/auth/login', {
            params: { header: { Origin: this.origin } },
            body,
            headers,
          }),
        ),
      );
      this.checkEpoch(epoch);
      const loginEpoch = ++this.epoch;
      this.access = null;
      this.clearCache();
      try {
        await this.acceptGrant(grant, loginEpoch);
      } catch (error) {
        if (loginEpoch === this.epoch) this.reset('unavailable');
        throw error;
      }
      return grant.user;
    });

  register = (body: Schemas['RegisterRequest']) =>
    this.exclusive(() =>
      this.cookieAction(async (headers) =>
        unwrap(
          await this.api.POST('/api/v1/auth/register', {
            params: { header: { Origin: this.origin } },
            body,
            headers,
          }),
        ),
      ),
    );

  logout = () =>
    this.exclusive(async () => {
      await this.cookieAction(async (headers) => {
        const result = await this.api.POST('/api/v1/auth/logout', {
          params: { header: { Origin: this.origin } },
          headers: {
            ...headers,
            ...(this.access ? { Authorization: `Bearer ${this.access}` } : {}),
          },
        });
        if (!result.response.ok)
          throw new ApiError(result.response.status, result.error, result.response.headers);
      });
      this.reset('anonymous');
      this.channel?.postMessage('logout');
    });

  updateProfile = async (body: Schemas['UserPatch']) => {
    const epoch = this.epoch;
    const user = unwrap(await this.api.PATCH('/api/v1/me', { body }));
    this.checkEpoch(epoch);
    if (this.state.user?.id === user.id) this.publish({ status: 'authenticated', user });
    return user;
  };

  private async transport(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (url.origin !== this.origin) throw new Error('Cross-origin API request blocked');
    if (url.pathname.startsWith('/api/v1/auth/'))
      return this.network(new Request(request, { cache: 'no-store' }));
    const isPublic =
      (request.method === 'GET' &&
        /^(?:\/api\/v1\/(?:reference|venues(?:\/[^/]+)?|offers(?:\/[^/]+)?)|\/health\/(?:live|ready))$/.test(
          url.pathname,
        )) ||
      (request.method === 'POST' && url.pathname === '/api/v1/catalog/interactions');
    if (isPublic) return this.network(request);
    const epoch = this.epoch;
    const token = this.access;
    const send = (source: Request, bearer: string | null) => {
      const headers = new Headers(source.headers);
      headers.delete('Authorization');
      if (bearer) headers.set('Authorization', `Bearer ${bearer}`);
      return this.network(new Request(source, { headers }));
    };
    const response = await send(request.clone(), token);
    this.checkEpoch(epoch);
    if (response.status !== 401 || !token) return response;
    if (request.signal.aborted) throw new DOMException('Aborted', 'AbortError');
    // A concurrent request may already have refreshed the same token.
    if (this.access === token && !(await this.refresh())) return response;
    this.checkEpoch(epoch);
    if (!this.access) return response;
    const retried = await send(request, this.access);
    this.checkEpoch(epoch);
    if (retried.status === 401) this.reset('anonymous');
    return retried;
  }
}
