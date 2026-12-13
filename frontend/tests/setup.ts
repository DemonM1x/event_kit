import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { transferableAbortController } from 'node:util';
import { afterAll, afterEach, beforeAll, vi } from 'vitest';
import { server } from './mocks/server';

// Vitest 3.2.4 exposes jsdom AbortSignal, but Node 24 Request requires
// the native signal. Keep fetch/MSW and TanStack Query in the same realm.
// This only affects tests; production cancellation stays unchanged.
const nativeController = transferableAbortController();
vi.stubGlobal('AbortController', nativeController.constructor);
vi.stubGlobal('AbortSignal', nativeController.signal.constructor);

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
  cleanup();
  server.resetHandlers();
});
afterAll(() => {
  server.close();
  vi.unstubAllGlobals();
});
