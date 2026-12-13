import type { components } from '@/api/generated/schema';

type S = components['schemas'];
export type Run = S['RecommendationRunRead'];
export type Bundle = S['BundleRead'];
export type Candidate = S['VenueCandidate'];
export type GenerateRequest = S['GenerateRequest'];
export const strategies: Record<Bundle['strategy'], string> = {
  cheapest: 'Экономичный',
  balanced: 'Сбалансированный',
  fewer_suppliers: 'Меньше поставщиков',
};
export const availabilityLabels: Record<Bundle['availability'], string> = {
  available: 'Доступность по календарю',
  unknown: 'Требуется подтверждение',
  unavailable: 'Недоступно',
};
const reasons: Record<string, string> = {
  NO_VENUE: 'Не найдены площадки, удовлетворяющие параметрам события.',
  NO_COMPATIBLE_OFFERS: 'Не удалось подобрать полный совместимый комплект.',
  BUDGET_EXCEEDED: 'Некоторые варианты превышают бюджет.',
  AVAILABILITY_UNKNOWN: 'Доступность некоторых позиций не подтверждена.',
  SEARCH_LIMIT: 'Достигнут предел поиска. Возможно, существуют другие варианты.',
};
export function diagnosticLabel(code: string) {
  return Object.prototype.hasOwnProperty.call(reasons, code)
    ? reasons[code]
    : `Код диагностики: ${code}`;
}
export function runState(run: Run, eventVersion: number, now: number) {
  if (run.event_version !== eventVersion) return 'stale';
  if (Date.parse(run.expires_at) <= now) return 'expired';
  return 'current';
}
export const stateLabels = {
  stale: 'Мероприятие изменено',
  expired: 'Срок действия истёк',
  current: 'Срок действия не истёк',
};
export function budgetShare(bundle: Bundle) {
  // Use the budget snapshot, not today's event budget, for historical runs.
  const budget = bundle.total_minor + bundle.budget_reserve_minor;
  return budget > 0 ? Math.min(100, Math.max(0, (bundle.total_minor / budget) * 100)) : 0;
}
export const PAGE_SIZE = 12;
export const MAX_OFFSET = 10000;
export function pageOffset(value: string | null) {
  const page = Number(value ?? '1');
  return Number.isSafeInteger(page) && page >= 1
    ? Math.min(page - 1, Math.floor(MAX_OFFSET / PAGE_SIZE)) * PAGE_SIZE
    : 0;
}

// A retry after a lost response must keep the original UUID and exact body.
export type Attempt = { key: string; venueId: string | null; eventVersion: number };
export function generationAttempt(
  previous: Attempt | null,
  venueId: string | null,
  eventVersion: number,
  makeKey: () => string,
): Attempt {
  if (previous?.venueId === venueId && previous.eventVersion === eventVersion) return previous;
  return { key: makeKey(), venueId, eventVersion };
}
