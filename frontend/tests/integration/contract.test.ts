import { describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import readyError from '../../../contracts/examples/healthReady/error.json';
import reference from '../../../contracts/examples/getReference/response.json';
import { server } from '../mocks/server';

// Infrastructure smoke: verify MSW can reuse backend-owned fixtures.
// Typed application API transport is intentionally deferred to F1.
describe('MSW contract fixtures', () => {
  it('serves the shared reference fixture', async () => {
    const response = await fetch('http://localhost:5173/api/v1/reference');
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(reference);
  });
  it('serves the shared readiness error fixture', async () => {
    const url = 'http://localhost:5173/health/ready';
    server.use(http.get(url, () => HttpResponse.json(readyError, { status: 503 })));
    const response = await fetch(url);
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual(readyError);
  });
});
