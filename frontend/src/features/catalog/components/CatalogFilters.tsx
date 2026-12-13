import { useState, type FormEvent } from 'react';
import type { components } from '@/api/generated/schema';
import { categories, formats } from '../utils/labels';
import { offerFilters, venueFilters, rublesToMinor, type CatalogMode } from '../utils/filters';

export function CatalogFilters({
  mode,
  params,
  reference,
  apply,
}: {
  mode: CatalogMode;
  params: URLSearchParams;
  reference: components['schemas']['ReferenceRead'];
  apply: (next: URLSearchParams) => void;
}) {
  const common = mode === 'venues' ? venueFilters(params) : offerFilters(params);
  const [error, setError] = useState('');
  const venue = venueFilters(params);
  const offer = offerFilters(params);
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = new URLSearchParams();
    const form = new FormData(event.currentTarget);
    for (const [key, value] of form)
      if (typeof value === 'string' && value !== '') next.set(key, value);
    if (next.has('max_price') && rublesToMinor(next.get('max_price')) === undefined) {
      setError('Укажите ставку от 0,01 до 1 000 000 000 ₽, не более двух знаков после запятой.');
      return;
    }
    if (next.get('sort') === 'newest') next.delete('sort');
    setError('');
    apply(next);
  }
  return (
    <form className="catalog-filters" onSubmit={submit} aria-label="Фильтры каталога">
      <div className="catalog-search">
        <label htmlFor="catalog-q">Поиск по названию</label>
        <input
          id="catalog-q"
          name="q"
          type="search"
          maxLength={100}
          defaultValue={common.q ?? ''}
          placeholder={mode === 'venues' ? 'Например, конференц-зал' : 'Например, микрофон'}
        />
      </div>
      <div>
        <label htmlFor="catalog-city">Город</label>
        <select id="catalog-city" name="city_id" defaultValue={common.city_id ?? ''}>
          <option value="">Все города</option>
          {reference.cities.map((city) => (
            <option key={city.id} value={city.id}>
              {city.name}
            </option>
          ))}
        </select>
      </div>
      {mode === 'venues' ? (
        <>
          <div>
            <label htmlFor="catalog-guests">Количество гостей</label>
            <input
              id="catalog-guests"
              name="guests_count"
              type="number"
              min="1"
              max="1000"
              step="1"
              defaultValue={venue.guests_count ?? ''}
              placeholder="Любое"
            />
          </div>
          <div>
            <label htmlFor="catalog-format">Формат события</label>
            <select id="catalog-format" name="format" defaultValue={venue.format ?? ''}>
              <option value="">Все форматы</option>
              {reference.event_formats.map((format) => (
                <option key={format} value={format}>
                  {formats[format]}
                </option>
              ))}
            </select>
          </div>
        </>
      ) : (
        <>
          <div>
            <label htmlFor="catalog-kind">Тип предложения</label>
            <select id="catalog-kind" name="kind" defaultValue={offer.kind ?? ''}>
              <option value="">Все типы</option>
              <option value="product">Оборудование и товары</option>
              <option value="service">Услуги</option>
            </select>
          </div>
          <div>
            <label htmlFor="catalog-category">Категория</label>
            <select id="catalog-category" name="category" defaultValue={offer.category ?? ''}>
              <option value="">Все категории</option>
              {reference.categories
                .filter((category) => category !== 'venue')
                .map((category) => (
                  <option key={category} value={category}>
                    {categories[category]}
                  </option>
                ))}
            </select>
          </div>
        </>
      )}
      <div>
        <label htmlFor="catalog-price">Макс. ставка, ₽</label>
        <input
          id="catalog-price"
          name="max_price"
          inputMode="decimal"
          defaultValue={common.max_price_minor ? String(common.max_price_minor / 100) : ''}
          placeholder="Без ограничения"
          aria-invalid={!!error}
          aria-describedby={error ? 'catalog-filter-error' : 'catalog-price-note'}
        />
        <small id="catalog-price-note">Не итоговая смета</small>
      </div>
      <div>
        <label htmlFor="catalog-sort">Сортировка</label>
        <select id="catalog-sort" name="sort" defaultValue={common.sort}>
          <option value="newest">Сначала новые</option>
          <option value="price_asc">По возрастанию ставки</option>
          <option value="price_desc">По убыванию ставки</option>
        </select>
      </div>
      <div className="catalog-filter-actions">
        <button className="button--primary catalog-primary" type="submit">
          Найти
        </button>
        <button
          className="button--secondary"
          type="button"
          onClick={(event) => {
            event.currentTarget.form?.reset();
            setError('');
            apply(new URLSearchParams());
          }}
        >
          Сбросить
        </button>
      </div>
      {error && (
        <p className="field-error catalog-filter-error" role="alert" id="catalog-filter-error">
          {error}
        </p>
      )}
    </form>
  );
}
