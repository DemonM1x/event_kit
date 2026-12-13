import { z } from 'zod';
import type { components } from '@/api/generated/schema';

type S = components['schemas'];
export type Company = S['CompanyRead'];
export type Venue = S['VenueRead'];
export type Offer = S['OfferRead'];
export type Reference = S['ReferenceRead'];
export type Item = S['IncludedItem'];
export type Kind = 'venues' | 'offers';
export type Status = S['ListingStatus'];
export type Interval = S['AvailabilityRead'];
export const statusLabels: Record<Status, string> = {
  draft: 'Черновик',
  published: 'Опубликовано',
  archived: 'В архиве',
};
export const transitions: Record<Status, Status[]> = {
  draft: ['published', 'archived'],
  published: ['draft', 'archived'],
  archived: [],
};
export const categoryCodes: Record<S['OfferCategory'], S['RequirementCode'][]> = {
  av: ['projector', 'screen', 'microphone', 'sound_system', 'video_recording', 'lighting'],
  furniture: ['chairs', 'tables'],
  catering: ['catering'],
};
export function minor(value: string): number {
  const normalized = value.trim().replace(',', '.');
  if (!/^\d+(?:\.\d{1,2})?$/.test(normalized)) return NaN;
  const [whole, fraction = ''] = normalized.split('.');
  const result = Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
  return Number.isSafeInteger(result) && result <= 100000000000 ? result : NaN;
}
const text = (min: number, max: number) => z.string().trim().min(min).max(max);
const int = (min: number, max: number) => z.number().int().min(min).max(max);
const cities = z
  .array(z.string().uuid())
  .min(1)
  .max(20)
  .refine((a) => new Set(a).size === a.length);
const item = z.object({
  code: z.enum([
    'chairs',
    'tables',
    'projector',
    'screen',
    'microphone',
    'sound_system',
    'wifi',
    'catering',
    'video_recording',
    'lighting',
  ]),
  quantity: int(1, 10000),
});
const unique = (items: Item[]) => new Set(items.map((i) => i.code)).size === items.length;
export const companySchema = z.object({
  name: text(2, 160),
  description: text(0, 3000),
  contact_email: z.string().trim().email().max(254),
  contact_phone: z
    .string()
    .regex(/^\+[1-9][0-9]{1,14}$/)
    .nullable(),
  city_ids: cities,
});
const base = z.object({
  title: text(2, 160),
  description: text(0, 3000),
  price_minor: int(1, 100000000000),
  power_watts: int(0, 1000000),
});
export const venueSchema = base.extend({
  city_id: z.string().uuid(),
  address: text(3, 250),
  capacity: int(1, 10000),
  price_unit: z.enum(['hour', 'day']),
  formats: z
    .array(z.enum(['talks', 'banquet', 'party', 'workshop', 'networking']))
    .min(1)
    .max(5)
    .refine((a) => new Set(a).size === a.length),
  included_items: z.array(item).max(30).refine(unique),
  external_catering_allowed: z.boolean(),
  setup_buffer_minutes: int(0, 360),
  teardown_buffer_minutes: int(0, 360),
});
export const offerSchema = base
  .extend({
    kind: z.enum(['product', 'service']),
    category: z.enum(['av', 'furniture', 'catering']),
    city_ids: cities,
    price_unit: z.enum(['item', 'hour', 'day', 'person', 'flat']),
    quantity_available: int(1, 10000),
    provides: z.array(item).min(1).max(10).refine(unique),
    delivery_minor: int(0, 100000000000),
    setup_minutes: int(0, 360),
    teardown_minutes: int(0, 360),
  })
  .superRefine((v, ctx) => {
    if (v.provides.some((i) => !categoryCodes[v.category].includes(i.code)))
      ctx.addIssue({
        code: 'custom',
        path: ['provides'],
        message: 'Выберите позиции из категории предложения.',
      });
    for (const [code, unit] of [
      ['catering', 'person'],
      ['video_recording', 'hour'],
    ] as const)
      if (
        v.provides.some((i) => i.code === code) &&
        (v.provides.length !== 1 ||
          v.provides[0]?.quantity !== 1 ||
          v.price_unit !== unit ||
          v.kind !== 'service')
      )
        ctx.addIssue({
          code: 'custom',
          path: ['provides'],
          message:
            'Кейтеринг и видеосъёмка оформляются отдельной услугой, количество 1, тариф за человека или час соответственно.',
        });
    if (v.price_unit === 'person' && v.category !== 'catering')
      ctx.addIssue({
        code: 'custom',
        path: ['price_unit'],
        message: 'Тариф за человека доступен только для кейтеринга.',
      });
  });
export function intervalValid(start: string, end: string) {
  const duration = Date.parse(end) - Date.parse(start);
  return duration > 0 && duration <= 366 * 86400000;
}
