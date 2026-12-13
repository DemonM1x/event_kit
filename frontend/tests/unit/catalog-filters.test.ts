import { describe, expect, it } from 'vitest';
import {
  offerFilters,
  pageOffset,
  rublesToMinor,
  venueFilters,
  withPage,
} from '@/features/catalog/utils/filters';
import { money, priceUnit } from '@/features/catalog/utils/labels';
import { postLoginPath } from '@/features/auth/routes';

const city = '10000000-0000-4000-8000-000000000001';
describe('F3 URL filters and money', () => {
  for (const [input, expected] of [
    ['0,01', 1],
    ['12.34', 1234],
    ['100', 10000],
    ['1000000000', 100000000000],
  ] as const) {
    it(`converts ${input} rubles exactly`, () => expect(rublesToMinor(input)).toBe(expected));
  }
  it.each(['', '0', '-1', '1e3', '1.001', '1000000000.01', 'Infinity'])(
    'rejects invalid rate %s',
    (input) => {
      expect(rublesToMinor(input)).toBeUndefined();
    },
  );
  it('creates only contracted venue query parameters', () => {
    const params = new URLSearchParams({
      city_id: city,
      q: 'Зал',
      guests_count: '70',
      format: 'talks',
      max_price: '15000,50',
      sort: 'price_asc',
      page: '2',
      kind: 'product',
      date: '2027-01-01',
    });
    expect(venueFilters(params)).toEqual({
      city_id: city,
      q: 'Зал',
      guests_count: 70,
      format: 'talks',
      max_price_minor: 1500050,
      sort: 'price_asc',
      limit: 12,
      offset: 12,
    });
  });
  it('rejects invalid filters from direct links and clamps invalid pages to the first', () => {
    const params = new URLSearchParams({
      city_id: 'bad',
      q: 'x'.repeat(101),
      guests_count: '1001',
      format: 'fake',
      max_price: '-5',
      sort: 'bad',
      page: '99999',
    });
    expect(venueFilters(params)).toEqual({
      city_id: undefined,
      q: undefined,
      guests_count: undefined,
      format: undefined,
      max_price_minor: undefined,
      sort: 'newest',
      limit: 12,
      offset: 0,
    });
  });
  it('uses offer kind and category, not venue filters', () => {
    const query = offerFilters(
      new URLSearchParams({ kind: 'service', category: 'catering', guests_count: '10' }),
    );
    expect(query).toMatchObject({ kind: 'service', category: 'catering' });
    expect(query).not.toHaveProperty('guests_count');
  });
  it('keeps filters during pagination', () => {
    const next = withPage(new URLSearchParams('q=hall&sort=price_asc'), 24);
    expect(next.get('q')).toBe('hall');
    expect(pageOffset(next)).toBe(24);
    expect(withPage(next, 0).has('page')).toBe(false);
  });
  it('formats minor units and billing units', () => {
    expect(money(250050).replace(/\s/g, '')).toBe('2500,5₽');
    expect(priceUnit('person')).toBe('за человека');
  });
  it('allows only known internal return paths', () => {
    expect(postLoginPath('customer', '/customer/favorites')).toBe('/customer/favorites');
    expect(postLoginPath('seller', '/customer/favorites')).toBe('/seller');
    expect(postLoginPath('customer', `//example.com`)).toBe('/customer');
    expect(postLoginPath('customer', `/venues/${city}`)).toBe(`/venues/${city}`);
  });
});
