import { z } from 'zod';
import type { components } from '@/api/generated/schema';
import { cityInstant, localDateTime } from './time';

type S = components['schemas'];
export type EventRead = S['EventRead'];
export type EventWrite = S['EventWrite'];
export type Reference = S['ReferenceRead'];
export type Requirement = S['RequirementInput'];
export const eventTypes: Record<S['EventType'], string> = {
  conference: 'Конференция',
  birthday: 'День рождения',
  corporate: 'Корпоратив',
};
export const priorities: Record<S['Priority'], string> = {
  required: 'Обязательно',
  optional: 'Желательно',
};
export type EventFields = {
  title: string;
  city_id: string;
  event_type: string;
  format: string;
  local_start: string;
  duration_minutes: string;
  guests_count: string;
  budget: string;
  requirements: Requirement[];
};
export type FieldIssues = Partial<Record<keyof EventFields, string>>;
export const stepFields = [
  ['title', 'city_id', 'event_type', 'format'],
  ['local_start', 'duration_minutes', 'guests_count', 'budget'],
  ['requirements'],
] as const satisfies readonly (readonly (keyof EventFields)[])[];

// Parse decimal rubles without floating point rounding errors.
export function budgetMinor(input: string): number | null {
  const match = /^(\d+)(?:[.,](\d{1,2}))?$/.exec(input.trim());
  if (!match?.[1]) return null;
  const minor = Number(match[1]) * 100 + Number((match[2] ?? '').padEnd(2, '0'));
  return Number.isSafeInteger(minor) && minor >= 1 && minor <= 100_000_000_000 ? minor : null;
}
const integer = (min: number, max: number, message: string, step = 1) =>
  z
    .string()
    .refine(
      (value) =>
        /^\d+$/.test(value) &&
        Number(value) >= min &&
        Number(value) <= max &&
        Number(value) % step === 0,
      message,
    );
const base = z.object({
  title: z.string().trim().min(2, 'Введите минимум 2 символа.').max(120, 'Максимум 120 символов.'),
  city_id: z.string().uuid('Выберите город.'),
  event_type: z.string().min(1, 'Выберите тип мероприятия.'),
  format: z.string().min(1, 'Выберите формат.'),
  local_start: z.string().min(1, 'Укажите дату и время.'),
  duration_minutes: integer(60, 1440, 'От 60 до 1440 минут, с шагом 30.', 30),
  guests_count: integer(1, 1000, 'От 1 до 1000 гостей.'),
  budget: z
    .string()
    .refine(
      (value) => budgetMinor(value) !== null,
      'От 0,01 до 1 000 000 000 ₽, не более двух знаков после запятой.',
    ),
  requirements: z
    .array(z.object({ code: z.string(), priority: z.enum(['required', 'optional']) }))
    .max(20, 'Не более 20 требований.'),
});
export function initialFields(reference: Reference, event?: EventRead): EventFields {
  const city = reference.cities.find((c) => c.id === event?.city_id);
  return event
    ? {
        title: event.title,
        city_id: event.city_id,
        event_type: event.event_type,
        format: event.format,
        local_start: city ? localDateTime(event.starts_at, city.timezone) : '',
        duration_minutes: String(event.duration_minutes),
        guests_count: String(event.guests_count),
        budget: (event.budget_minor / 100).toFixed(2),
        requirements: event.requirements.map((r) => ({ ...r })),
      }
    : {
        title: '',
        city_id: '',
        event_type: '',
        format: '',
        local_start: '',
        duration_minutes: '120',
        guests_count: '',
        budget: '',
        requirements: [],
      };
}
export function startInstant(
  fields: EventFields,
  reference: Reference,
  original?: EventRead,
): string | null {
  const city = reference.cities.find((c) => c.id === fields.city_id);
  if (!city) return null;
  // Retain original seconds and disambiguation when its displayed minute is unchanged.
  if (original && localDateTime(original.starts_at, city.timezone) === fields.local_start)
    return original.starts_at;
  return cityInstant(fields.local_start, city.timezone);
}
export function validateFields(
  fields: EventFields,
  reference: Reference,
  original?: EventRead,
  now = Date.now(),
): FieldIssues {
  const issues: FieldIssues = {};
  const result = base.safeParse(fields);
  if (!result.success)
    for (const issue of result.error.issues) {
      const field = issue.path[0] as keyof EventFields;
      issues[field] ??= issue.message;
    }
  const type = reference.event_types.find((t) => t === fields.event_type);
  if (!reference.cities.some((c) => c.id === fields.city_id))
    issues.city_id = 'Выберите доступный город.';
  if (!type) issues.event_type = 'Выберите тип мероприятия.';
  if (!type || !reference.allowed_formats[type]?.some((f) => f === fields.format))
    issues.format = 'Выберите допустимый формат.';
  const start = startInstant(fields, reference, original);
  if (!start) issues.local_start = 'Укажите существующее однозначное местное время.';
  else if (
    (!original ||
      Date.parse(original.starts_at) !== Date.parse(start) ||
      original.duration_minutes !== Number(fields.duration_minutes)) &&
    Date.parse(start) <= now
  )
    issues.local_start = 'Начало должно быть в будущем.';
  const codes = fields.requirements.map((r) => r.code);
  if (
    new Set(codes).size !== codes.length ||
    codes.some((c) => !reference.requirement_codes.includes(c))
  )
    issues.requirements = 'Выберите уникальные требования из справочника.';
  return issues;
}
export function eventPayload(
  fields: EventFields,
  reference: Reference,
  original?: EventRead,
): { issues: FieldIssues; body?: never } | { body: EventWrite; issues?: never } {
  const issues = validateFields(fields, reference, original);
  if (Object.keys(issues).length) return { issues };
  const event_type = reference.event_types.find((t) => t === fields.event_type);
  const format =
    event_type && reference.allowed_formats[event_type]?.find((f) => f === fields.format);
  const starts_at = startInstant(fields, reference, original);
  const budget_minor = budgetMinor(fields.budget);
  if (!event_type || !format || !starts_at || budget_minor === null)
    return { issues: { local_start: 'Проверьте параметры мероприятия.' } };
  return {
    body: {
      title: fields.title.trim(),
      city_id: fields.city_id,
      event_type,
      format,
      starts_at,
      duration_minutes: Number(fields.duration_minutes),
      guests_count: Number(fields.guests_count),
      budget_minor,
      requirements: fields.requirements,
    },
  };
}
