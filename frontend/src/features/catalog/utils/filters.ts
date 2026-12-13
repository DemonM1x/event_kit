import { z } from 'zod';
import type { paths } from '@/api/generated/schema';

export const PAGE_SIZE = 12;
export const MAX_OFFSET = 10000;
export const MAX_PRICE_MINOR = 100000000000;
export type VenueFilters = NonNullable<paths['/api/v1/venues']['get']['parameters']['query']>;
export type OfferFilters = NonNullable<paths['/api/v1/offers']['get']['parameters']['query']>;
export type CatalogMode = 'venues' | 'offers';

const uuid = z.uuid();
const sortSchema = z.enum(['newest', 'price_asc', 'price_desc']);
const formatSchema = z.enum(['talks', 'banquet', 'party', 'workshop', 'networking']);
const categorySchema = z.enum(['av', 'furniture', 'catering']);
const kindSchema = z.enum(['product', 'service']);

function integer(value: string | null, min: number, max: number) {
  if (!value || !/^\d+$/.test(value)) return undefined;
  const number = Number(value);
  return Number.isSafeInteger(number) && number >= min && number <= max ? number : undefined;
}

// Parse decimal rubles without floating-point multiplication.
export function rublesToMinor(value: string | null): number | undefined {
  if (!value || !/^\d{1,10}([.,]\d{1,2})?$/.test(value)) return undefined;
  const [whole = '', fractional = ''] = value.replace(',', '.').split('.');
  const result = Number(whole) * 100 + Number(fractional.padEnd(2, '0'));
  return result >= 1 && result <= MAX_PRICE_MINOR ? result : undefined;
}

export function pageOffset(params: URLSearchParams) {
  const page = integer(params.get('page'), 1, Math.floor(MAX_OFFSET / PAGE_SIZE) + 1) ?? 1;
  return (page - 1) * PAGE_SIZE;
}

function commonFilters(params: URLSearchParams) {
  const q = params.get('q');
  return {
    limit: PAGE_SIZE,
    offset: pageOffset(params),
    q: q && q.length <= 100 && !/[\p{Cc}\p{Cf}]/u.test(q) ? q : undefined,
    city_id: uuid.safeParse(params.get('city_id')).data,
    max_price_minor: rublesToMinor(params.get('max_price')),
    sort: sortSchema.safeParse(params.get('sort')).data ?? ('newest' as const),
  };
}

export function venueFilters(params: URLSearchParams): VenueFilters {
  return {
    ...commonFilters(params),
    guests_count: integer(params.get('guests_count'), 1, 1000),
    format: formatSchema.safeParse(params.get('format')).data,
  };
}

export function offerFilters(params: URLSearchParams): OfferFilters {
  return {
    ...commonFilters(params),
    category: categorySchema.safeParse(params.get('category')).data,
    kind: kindSchema.safeParse(params.get('kind')).data,
  };
}

export function withPage(params: URLSearchParams, offset: number) {
  const next = new URLSearchParams(params);
  if (offset <= 0) next.delete('page');
  else next.set('page', String(Math.floor(offset / PAGE_SIZE) + 1));
  return next;
}
