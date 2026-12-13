import { describe, expect, it } from 'vitest';
import {
  canCancel,
  canRequest,
  createAttempt,
  inquiryBody,
  validateContact,
  type Inquiry,
  type CostLine,
  type ContactFields,
} from '@/features/inquiries/model';
import { postLoginPath } from '@/features/auth/routes';
import type { Bundle, Run } from '@/features/recommendations/utils/model';
import inquiryFixture from '../../../contracts/examples/getInquiry/response.json';
import runFixture from '../../../contracts/examples/getRecommendationRun/response.json';

const inquiry = inquiryFixture as Inquiry;
const line = inquiry.items[0]!.lines[0] as CostLine;
const bundle: Bundle = {
  id: inquiry.bundle_id,
  venue_id: line.listing_id,
  strategy: 'balanced',
  score: 90,
  total_minor: line.total_minor,
  budget_reserve_minor: 100000,
  supplier_count: 1,
  availability: 'unknown',
  requirements: [],
  unfulfilled_optional: [],
  explanations: [],
  lines: [line],
};
const now = Date.parse('2027-03-01T10:00:00Z');
const run: Run = {
  ...(runFixture as Run),
  status: 'ok',
  bundles: [bundle],
  expires_at: new Date(now + 1800000).toISOString(),
};
const future = new Date(now + 86400000).toISOString();
const contact: ContactFields = {
  name: ' Ирина Пример ',
  email: ' IRINA@example.com ',
  phone: ' +79991234567 ',
  message: ' Привет ',
};
describe('F7.0 inquiry domain rules', () => {
  it('cancels a pending inquiry', () => expect(canCancel(inquiry)).toBe(true));
  it('allows cancellation of pending and rejected items together', () =>
    expect(
      canCancel({ items: [inquiry.items[0]!, { ...inquiry.items[0]!, status: 'rejected' }] }),
    ).toBe(true));
  it('cannot cancel after any supplier accepts', () =>
    expect(
      canCancel({ items: [inquiry.items[0]!, { ...inquiry.items[0]!, status: 'accepted' }] }),
    ).toBe(false));
  it('cannot cancel if no pending items', () =>
    expect(canCancel({ items: [{ ...inquiry.items[0]!, status: 'rejected' }] })).toBe(false));
  it('allows unknown availability with supplier confirmation', () =>
    expect(canRequest(run, bundle, run.event_version, future, now)).toBe(true));
  it('blocks expired and stale calculations', () => {
    expect(canRequest(run, bundle, run.event_version + 1, future, now)).toBe(false);
    expect(canRequest(run, bundle, run.event_version, future, Date.parse(run.expires_at))).toBe(
      false,
    );
  });
  it('blocks past events and unavailable bundles', () => {
    expect(canRequest(run, bundle, run.event_version, new Date(now).toISOString(), now)).toBe(
      false,
    );
    expect(
      canRequest(run, { ...bundle, availability: 'unavailable' }, run.event_version, future, now),
    ).toBe(false);
  });
  it('blocks unrelated or no-match bundles', () => {
    expect(canRequest(run, { ...bundle, id: 'other' }, run.event_version, future, now)).toBe(false);
    expect(canRequest({ ...run, status: 'no_match' }, bundle, run.event_version, future, now)).toBe(
      false,
    );
  });
  it('validates and normalizes contacts', () => {
    expect(validateContact(contact)).toBeNull();
    expect(inquiryBody(contact, run.id, bundle.id)).toEqual({
      run_id: run.id,
      bundle_id: bundle.id,
      contact_name: 'Ирина Пример',
      contact_email: 'irina@example.com',
      contact_phone: '+79991234567',
      message: 'Привет',
    });
    expect(inquiryBody({ ...contact, phone: '' }, run.id, bundle.id).contact_phone).toBeNull();
  });
  it('rejects invalid contacts', () => {
    expect(validateContact({ ...contact, name: ' ' })).not.toBeNull();
    expect(validateContact({ ...contact, email: 'wrong' })).not.toBeNull();
    expect(validateContact({ ...contact, phone: '89991234567' })).not.toBeNull();
    expect(validateContact({ ...contact, message: 'a'.repeat(1001) })).not.toBeNull();
  });
  it('pins the exact request on retry and replaces key for changed payload', () => {
    const body = inquiryBody(contact, run.id, bundle.id);
    const first = createAttempt(null, body, () => 'key-1');
    expect(createAttempt(first, { ...body }, () => 'key-2')).toBe(first);
    expect(createAttempt(first, { ...body, message: 'new' }, () => 'key-2').key).toBe('key-2');
  });
  it('only restores permitted inquiry destinations after login', () => {
    const customer = `/customer/inquiries/${inquiry.id}`;
    const seller = `/seller/inquiries/${inquiry.items[0]!.id}`;
    const create = `/customer/events/${inquiry.event_id}/recommendations/${run.id}/bundles/${bundle.id}/inquiry`;
    expect(postLoginPath('customer', customer)).toBe(customer);
    expect(postLoginPath('seller', seller)).toBe(seller);
    expect(postLoginPath('customer', create)).toBe(create);
    expect(postLoginPath('seller', create)).toBe('/seller');
    expect(postLoginPath('customer', seller)).toBe('/customer');
  });
});
