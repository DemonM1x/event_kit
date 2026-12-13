import { QueryClient } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';
import { Session } from '@/api/session';
import { unwrap } from '@/api/errors';
import reference from '../../../contracts/examples/getReference/response.json';

describe('Node fetch and jsdom signal compatibility', () => {
  it('accepts a signal and propagates abort to the native Request', () => {
    const controller = new AbortController();
    const request = new Request('http://localhost:5173/api/v1/reference', {
      signal: controller.signal,
    });
    expect(request.signal.aborted).toBe(false);
    controller.abort();
    expect(request.signal.aborted).toBe(true);
  });

  it('loads the mocked reference with a TanStack Query cancellation signal', async () => {
    const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const session = new Session(cache, { api_base_url: '/api/v1' }, undefined, null);
    try {
      const result = await cache.fetchQuery({
        queryKey: ['reference-signal-test'],
        queryFn: async ({ signal }) =>
          unwrap(await session.api.GET('/api/v1/reference', { signal })),
      });
      expect(result).toEqual(reference);
    } finally {
      cache.clear();
    }
  });
});
