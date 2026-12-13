import type { components } from '@/api/generated/schema';

type S = components['schemas'];
export const formats: Record<S['EventFormat'], string> = {
  talks: 'Выступления',
  banquet: 'Банкет',
  party: 'Вечеринка',
  workshop: 'Мастер-класс',
  networking: 'Нетворкинг',
};
export const categories: Record<S['OfferCategory'], string> = {
  av: 'Звук, свет и видео',
  furniture: 'Мебель',
  catering: 'Кейтеринг',
};
export const kinds: Record<S['OfferKind'], string> = {
  product: 'Оборудование и товары',
  service: 'Услуга',
};
export const requirements: Record<S['RequirementCode'], string> = {
  chairs: 'Стулья',
  tables: 'Столы',
  projector: 'Проектор',
  screen: 'Экран',
  microphone: 'Микрофон',
  sound_system: 'Звуковая система',
  wifi: 'Wi-Fi',
  catering: 'Кейтеринг',
  video_recording: 'Видеосъёмка',
  lighting: 'Освещение',
};
const units: Record<S['OfferRead']['price_unit'], string> = {
  item: 'за единицу',
  hour: 'за час',
  day: 'за день',
  person: 'за человека',
  flat: 'за услугу',
};
const moneyFormat = new Intl.NumberFormat('ru-RU', {
  style: 'currency',
  currency: 'RUB',
  maximumFractionDigits: 2,
  minimumFractionDigits: 0,
});
export function money(minor: number) {
  return moneyFormat.format(minor / 100);
}
export function priceUnit(unit: S['OfferRead']['price_unit']) {
  return units[unit];
}
export function cityNames(ids: string[], cities: S['CityRead'][] | undefined) {
  if (!cities) return 'Город уточняется';
  return ids
    .map((id) => cities.find((city) => city.id === id)?.name ?? 'Город отсутствует в справочнике')
    .join(' · ');
}
