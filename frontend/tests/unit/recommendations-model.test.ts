import { describe, expect, it } from 'vitest';
import {
  budgetShare,
  diagnosticLabel,
  generationAttempt,
  pageOffset,
  runState,
  type Bundle,
  type Run,
} from '@/features/recommendations/utils/model';
import { postLoginPath } from '@/features/auth/routes';
import noMatch from '../../../contracts/examples/getRecommendationRun/response.json';

const run = noMatch as Run;
const now = Date.parse(run.created_at);
const path = `/customer/events/${run.event_id}/recommendations/${run.id}`;
describe('F6 recommendation presentation', () => {
  it('marks a run from an earlier event version stale', () => {
    expect(runState(run, run.event_version + 1, now)).toBe('stale');
  });
  it('expires exactly at the server expiry', () => {
    expect(runState(run, run.event_version, Date.parse(run.expires_at) - 1)).toBe('current');
    expect(runState(run, run.event_version, Date.parse(run.expires_at))).toBe('expired');
  });
  it('uses the original budget snapshot for a historical estimate', () => {
    expect(
      budgetShare({ total_minor: 15650000, budget_reserve_minor: 9350000 } as Bundle),
    ).toBeCloseTo(62.6);
  });
  it('does not divide by zero', () => {
    expect(budgetShare({ total_minor: 0, budget_reserve_minor: 0 } as Bundle)).toBe(0);
  });
  it('explains incomplete search without claiming impossibility', () => {
    expect(diagnosticLabel('SEARCH_LIMIT')).toContain('Возможно');
  });
  it('preserves unknown diagnostic codes', () => {
    expect(diagnosticLabel('FUTURE_CODE')).toContain('FUTURE_CODE');
  });
  it('limits pagination to the API offset bound', () => {
    expect(pageOffset('2')).toBe(12);
    expect(pageOffset('0')).toBe(0);
    expect(pageOffset('100000')).toBe(9996);
  });
  it('reuses the same idempotency key on retry', () => {
    const first = generationAttempt(null, null, 1, () => 'first');
    expect(generationAttempt(first, null, 1, () => 'second')).toBe(first);
    expect(generationAttempt(first, 'venue', 1, () => 'second').key).toBe('second');
    expect(generationAttempt(first, null, 2, () => 'third').key).toBe('third');
  });
  it('restores a safe recommendation URL only for customers', () => {
    expect(postLoginPath('customer', path)).toBe(path);
    expect(postLoginPath('seller', path)).toBe('/seller');
    expect(postLoginPath('customer', `${path}/evil`)).toBe('/customer');
  });
});
