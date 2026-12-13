import { describe, expect, it } from 'vitest';
import type { Reference, EventRead, EventFields } from '@/features/events/utils/form';
import {
  budgetMinor,
  eventPayload,
  initialFields,
  validateFields,
} from '@/features/events/utils/form';
import { cityInstant, localDateTime } from '@/features/events/utils/time';
import referenceFixture from '../../../contracts/examples/getReference/response.json';
import eventFixture from '../../../contracts/examples/getEvent/response.json';

const reference = referenceFixture as Reference;
const original = eventFixture as EventRead;
function fields(): EventFields {
  return {
    ...initialFields(reference, original),
    local_start: localDateTime(new Date(Date.now() + 86400000 * 3).toISOString(), 'Europe/Moscow'),
  };
}
describe('F4 event form', () => {
  it('converts rubles exactly to minor units', () => {
    expect(budgetMinor('1234,09')).toBe(123409);
    expect(budgetMinor('0.01')).toBe(1);
    expect(budgetMinor('1000000000')).toBe(100000000000);
  });
  it.each(['0', '-1', '1.999', '1e3', '1000000000.01', ''])(
    'rejects invalid budget %s',
    (value) => {
      expect(budgetMinor(value)).toBeNull();
    },
  );
  it('converts local city time to UTC independently of browser timezone', () => {
    expect(cityInstant('2027-03-15T10:00', 'Europe/Moscow')).toBe('2027-03-15T07:00:00.000Z');
    expect(localDateTime('2027-03-15T07:00:00Z', 'Europe/Moscow')).toBe('2027-03-15T10:00');
  });
  it('rejects nonexistent and ambiguous times during daylight saving transitions', () => {
    expect(cityInstant('2027-03-28T03:30', 'Europe/Tallinn')).toBeNull();
    expect(cityInstant('2027-10-31T03:30', 'Europe/Tallinn')).toBeNull();
    expect(cityInstant('2027-02-30T10:00', 'Europe/Moscow')).toBeNull();
  });
  it('uses the allowed formats from reference', () => {
    expect(
      validateFields({ ...fields(), event_type: 'birthday', format: 'talks' }, reference).format,
    ).toBeTruthy();
  });
  it('checks duration, guests and budget constraints', () => {
    const issues = validateFields(
      { ...fields(), duration_minutes: '61', guests_count: '1001', budget: '0' },
      reference,
    );
    expect(issues.duration_minutes).toBeTruthy();
    expect(issues.guests_count).toBeTruthy();
    expect(issues.budget).toBeTruthy();
  });
  it('rejects duplicate requirements', () => {
    const requirement = { code: 'wifi', priority: 'required' } as const;
    expect(
      validateFields({ ...fields(), requirements: [requirement, requirement] }, reference)
        .requirements,
    ).toBeTruthy();
  });
  it('permits empty requirements and emits only EventWrite properties', () => {
    const data = fields();
    const result = eventPayload(
      { ...data, title: '  Конференция  ', budget: '1000.10', requirements: [] },
      reference,
    );
    expect(result.body).toEqual({
      title: 'Конференция',
      city_id: data.city_id,
      event_type: data.event_type,
      format: data.format,
      starts_at: cityInstant(data.local_start, 'Europe/Moscow'),
      duration_minutes: Number(data.duration_minutes),
      guests_count: Number(data.guests_count),
      budget_minor: 100010,
      requirements: [],
    });
  });
  it('rejects past starts on create but preserves unchanged dates on edit', () => {
    const past = { ...original, starts_at: '2020-03-15T07:00:24Z' };
    const data = initialFields(reference, past);
    expect(validateFields(data, reference).local_start).toBeTruthy();
    expect(validateFields(data, reference, past).local_start).toBeUndefined();
    expect(eventPayload(data, reference, past).body?.starts_at).toBe(past.starts_at);
    expect(
      validateFields({ ...data, duration_minutes: '60' }, reference, past).local_start,
    ).toBeTruthy();
  });
});
