import type { components } from '@/api/generated/schema';
import type { Bundle, Run } from '@/features/recommendations/utils/model';
import { runState } from '@/features/recommendations/utils/model';

type S = components['schemas'];
export type Inquiry = S['InquiryRead'];
export type SellerInquiry = S['SellerInquiryRead'];
export type InquiryCreate = S['InquiryCreate'];
export type SellerDecision = S['SellerDecision'];
export type InquiryStatus = S['InquiryStatus'];
export type ItemStatus = S['InquiryItemStatus'];
export type CostLine = S['CostLine'];
export const statuses: Record<InquiryStatus, string> = {
  pending: 'Ожидает ответа',
  partial: 'Частично обработана',
  accepted: 'Принята',
  rejected: 'Отклонена',
  cancelled: 'Отменена',
};
export const itemStatuses: Record<ItemStatus, string> = {
  pending: statuses.pending,
  accepted: statuses.accepted,
  rejected: statuses.rejected,
  cancelled: statuses.cancelled,
};
export const PAGE_SIZE = 12;
export const MAX_OFFSET = 10000;
export function canCancel(inquiry: Pick<Inquiry, 'items'>) {
  return (
    inquiry.items.some((item) => item.status === 'pending') &&
    !inquiry.items.some((item) => item.status === 'accepted')
  );
}
export function canRequest(
  run: Run,
  bundle: Bundle,
  version: number,
  startsAt: string,
  now: number,
) {
  return (
    run.status === 'ok' &&
    run.bundles.some((item) => item.id === bundle.id) &&
    runState(run, version, now) === 'current' &&
    Date.parse(startsAt) > now &&
    bundle.availability !== 'unavailable'
  );
}
export type ContactFields = { name: string; email: string; phone: string; message: string };
export function validateContact(fields: ContactFields): string | null {
  const name = fields.name.trim();
  const email = fields.email.trim();
  const phone = fields.phone.trim();
  if (name.length < 2 || name.length > 100) return 'Имя должно содержать от 2 до 100 символов.';
  if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))
    return 'Введите корректную электронную почту.';
  if (phone && !/^\+[1-9][0-9]{1,14}$/.test(phone))
    return 'Телефон должен быть в международном формате, например +79991234567.';
  if (fields.message.length > 1000) return 'Сообщение должно содержать не более 1000 символов.';
  return null;
}
export function inquiryBody(fields: ContactFields, runId: string, bundleId: string): InquiryCreate {
  return {
    run_id: runId,
    bundle_id: bundleId,
    contact_name: fields.name.trim(),
    contact_email: fields.email.trim().toLowerCase(),
    contact_phone: fields.phone.trim() || null,
    message: fields.message.trim(),
  };
}
export type CreateAttempt = { key: string; body: InquiryCreate };
export function createAttempt(
  previous: CreateAttempt | null,
  body: InquiryCreate,
  makeKey: () => string,
): CreateAttempt {
  if (previous && JSON.stringify(previous.body) === JSON.stringify(body)) return previous;
  return { key: makeKey(), body };
}
