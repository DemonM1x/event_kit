import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { loadConfig } from '@/shared/config/config';
import { server } from '../mocks/server';

const url = 'http://localhost:5173/config.json';

describe('runtime configuration', () => {
  it('loads the checked-in public config', async () => {
    await expect(loadConfig()).resolves.toEqual({ api_base_url: '/api/v1' });
  });
  it('fails on unavailable config', async () => {
    server.use(http.get(url, () => new HttpResponse(null, { status: 503 })));
    await expect(loadConfig()).rejects.toThrow();
  });
  it('fails on invalid JSON schema', async () => {
    server.use(http.get(url, () => HttpResponse.json({ api_base_url: '/wrong' })));
    await expect(loadConfig()).rejects.toThrow();
  });
});
