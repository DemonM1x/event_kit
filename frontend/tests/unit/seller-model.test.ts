import { describe, expect, it } from 'vitest';
import {
  companySchema,
  venueSchema,
  offerSchema,
  minor,
  intervalValid,
  transitions,
} from '@/features/seller/model';
import { postLoginPath } from '@/features/auth/routes';
import company from '../../../contracts/examples/getSellerCompany/response.json';
import venue from '../../../contracts/examples/getSellerVenue/response.json';
import offer from '../../../contracts/examples/getSellerOffer/response.json';

describe('F5 supplier validation', () => {
  it('accepts the contract company fixture and strips read-only fields', () => {
    const result = companySchema.parse(company);
    expect(result).not.toHaveProperty('version');
    expect(result.city_ids).toEqual(company.city_ids);
  });
  it('rejects invalid company contact and missing cities', () => {
    expect(companySchema.safeParse({ ...company, contact_phone: '123' }).success).toBe(false);
    expect(companySchema.safeParse({ ...company, city_ids: [] }).success).toBe(false);
  });
  it('accepts the contract venue fixture', () => {
    expect(venueSchema.safeParse(venue).success).toBe(true);
  });
  it('rejects invalid venue capacity, formats and duplicate included items', () => {
    expect(venueSchema.safeParse({ ...venue, capacity: 0 }).success).toBe(false);
    expect(venueSchema.safeParse({ ...venue, formats: [] }).success).toBe(false);
    expect(
      venueSchema.safeParse({
        ...venue,
        included_items: [
          { code: 'chairs', quantity: 1 },
          { code: 'chairs', quantity: 2 },
        ],
      }).success,
    ).toBe(false);
  });
  it('accepts the contract offer fixture', () => {
    expect(offerSchema.safeParse(offer).success).toBe(true);
  });
  it('rejects mismatched category coverage', () => {
    expect(
      offerSchema.safeParse({
        ...offer,
        category: 'furniture',
        provides: [{ code: 'projector', quantity: 1 }],
      }).success,
    ).toBe(false);
  });
  it('requires catering to be a separate per-person service', () => {
    const v = {
      ...offer,
      category: 'catering',
      kind: 'service',
      price_unit: 'person',
      provides: [{ code: 'catering', quantity: 1 }],
    };
    expect(offerSchema.safeParse(v).success).toBe(true);
    expect(offerSchema.safeParse({ ...v, kind: 'product' }).success).toBe(false);
    expect(offerSchema.safeParse({ ...v, price_unit: 'hour' }).success).toBe(false);
  });
  it('requires video recording to be a separate hourly service', () => {
    const v = {
      ...offer,
      category: 'av',
      kind: 'service',
      price_unit: 'hour',
      provides: [{ code: 'video_recording', quantity: 1 }],
    };
    expect(offerSchema.safeParse(v).success).toBe(true);
    expect(
      offerSchema.safeParse({ ...v, provides: [{ code: 'video_recording', quantity: 2 }] }).success,
    ).toBe(false);
  });
  it('converts money without floating point rounding', () => {
    expect(minor('123,09')).toBe(12309);
    expect(minor('0')).toBe(0);
    expect(minor('0.01')).toBe(1);
    expect(minor('1000000000')).toBe(100000000000);
  });
  it.each(['-1', '1.001', '1e3', '', '1000000000.01'])('rejects invalid money %s', (v) =>
    expect(minor(v)).toBeNaN(),
  );
  it('checks interval bounds', () => {
    expect(intervalValid('2027-01-01T10:00Z', '2027-01-01T11:00Z')).toBe(true);
    expect(intervalValid('2027-01-01T10:00Z', '2027-01-01T10:00Z')).toBe(false);
    expect(intervalValid('2027-01-01T10:00Z', '2029-01-01T10:00Z')).toBe(false);
  });
  it('permits only supported listing transitions', () => {
    expect(transitions.draft).toEqual(['published', 'archived']);
    expect(transitions.published).toEqual(['draft', 'archived']);
    expect(transitions.archived).toEqual([]);
  });
  it('allows only seller destinations after seller login', () => {
    expect(postLoginPath('seller', '/seller/company')).toBe('/seller/company');
    expect(postLoginPath('customer', '/seller/company')).toBe('/customer');
    expect(postLoginPath('seller', 'https://example.com')).toBe('/seller');
  });
});
