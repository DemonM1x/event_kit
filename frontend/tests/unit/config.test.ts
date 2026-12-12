import { describe, expect, it } from 'vitest';
import { parseConfig } from '@/shared/config/config';

describe('public configuration', () => {
  it('accepts and freezes the exact same-origin API prefix', () => {
    const config = parseConfig({ api_base_url: '/api/v1' });
    expect(config.api_base_url).toBe('/api/v1');
    expect(Object.isFrozen(config)).toBe(true);
  });
  it.each([
    {},
    null,
    { api_base_url: 'https://example.com/api/v1' },
    { api_base_url: '//example.com' },
    { api_base_url: '/api/v1', extra: true },
    { api_base_url: 123 },
  ])('rejects invalid config %j', (input) => {
    expect(() => parseConfig(input)).toThrow();
  });
});
