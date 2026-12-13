import { useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { ApiError, errorMessage } from '@/api/errors';
import { useReference } from '@/features/catalog/api/queries';
import {
  categories,
  formats,
  requirements,
  money,
  priceUnit,
  cityNames,
} from '@/features/catalog/utils/labels';
import { cityInstant, displayDate } from '@/features/events/utils/time';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';
import {
  useCompany,
  useListings,
  useListing,
  useSaveCompany,
  useSaveVenue,
  useSaveOffer,
  useStatus,
  useIntervals,
  useAddInterval,
  useDeleteInterval,
  PAGE_SIZE,
} from './api';
import {
  companySchema,
  venueSchema,
  offerSchema,
  minor,
  intervalValid,
  transitions,
  statusLabels,
  categoryCodes,
} from './model';
import type { Company, Venue, Offer, Reference, Item, Kind, Status, Interval } from './model';
import type { components } from '@/api/generated/schema';
import type { z } from 'zod';
type S = components['schemas'];
const listingName = (kind: Kind) => (kind === 'venues' ? 'площадки' : 'предложения');
function message(e: unknown) {
  if (e instanceof ApiError && e.code === 'VERSION_CONFLICT')
    return 'Данные изменились на сервере. Скопируйте свои изменения и обновите страницу перед повторной попыткой.';
  if (e instanceof ApiError && e.details.length)
    return `${errorMessage(e)} ${e.details.map((d) => `${d.field}: ${d.message}`).join('; ')}`;
  return errorMessage(e);
}
function Heading({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="seller-heading">
      <div>
        <p className="eyebrow">Кабинет поставщика</p>
        <h1>{title}</h1>
      </div>
      {children}
    </div>
  );
}
function Pending({ error, retry }: { error?: unknown; retry?: () => void }) {
  return error ? (
    <div className="seller-panel" role="alert">
      <p>{message(error)}</p>
      {retry && (
        <button className="button--secondary" onClick={retry}>
          Повторить
        </button>
      )}
    </div>
  ) : (
    <p role="status" className="seller-panel">
      Загрузка…
    </p>
  );
}
function CompanyRequired() {
  return (
    <div className="seller-panel">
      <h2>Сначала создайте компанию</h2>
      <p>Укажите контактные данные и города работы, чтобы добавлять предложения.</p>
      <ButtonLink to="/seller/company">Создать компанию</ButtonLink>
    </div>
  );
}
function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="seller-field">
      <span>{label}</span>
      {children}
    </label>
  );
}
function TextField({
  label,
  name,
  value = '',
  maxLength,
  required = false,
  type = 'text',
}: {
  label: string;
  name: string;
  value?: string;
  maxLength?: number;
  required?: boolean;
  type?: string;
}) {
  return (
    <Field label={label}>
      <input
        name={name}
        defaultValue={value}
        maxLength={maxLength}
        required={required}
        type={type}
      />
    </Field>
  );
}
function NumberField({
  label,
  name,
  value,
  min = 0,
  max = 10000,
}: {
  label: string;
  name: string;
  value: number;
  min?: number;
  max?: number;
}) {
  return (
    <Field label={label}>
      <input type="number" name={name} defaultValue={value} min={min} max={max} step="1" required />
    </Field>
  );
}
function Choice({
  label,
  name,
  value,
  options,
}: {
  label: string;
  name: string;
  value: string;
  options: readonly (readonly [string, string])[];
}) {
  return (
    <Field label={label}>
      <select name={name} defaultValue={value} required>
        {options.map(([id, text]) => (
          <option key={id} value={id}>
            {text}
          </option>
        ))}
      </select>
    </Field>
  );
}
function Checks({
  label,
  name,
  selected,
  options,
}: {
  label: string;
  name: string;
  selected: readonly string[];
  options: readonly (readonly [string, string])[];
}) {
  return (
    <fieldset className="seller-checks">
      <legend>{label}</legend>
      {options.map(([id, text]) => (
        <label key={id}>
          <input type="checkbox" name={name} value={id} defaultChecked={selected.includes(id)} />
          {text}
        </label>
      ))}
    </fieldset>
  );
}
function ItemEditor({
  initial,
  codes,
  onChange,
}: {
  initial: Item[];
  codes: readonly Item['code'][];
  onChange: (items: Item[]) => void;
}) {
  return (
    <fieldset className="seller-checks">
      <legend>Состав и количество</legend>
      {codes.map((code) => {
        const current = initial.find((i) => i.code === code);
        return (
          <div className="seller-item" key={code}>
            <label>
              <input
                type="checkbox"
                checked={!!current}
                onChange={(e) =>
                  onChange(
                    e.target.checked
                      ? [...initial, { code, quantity: 1 }]
                      : initial.filter((i) => i.code !== code),
                  )
                }
              />
              {requirements[code]}
            </label>
            {current && (
              <input
                aria-label={`Количество: ${requirements[code]}`}
                type="number"
                min="1"
                max="10000"
                step="1"
                required
                value={Number.isNaN(current.quantity) ? '' : current.quantity}
                onChange={(e) =>
                  onChange(
                    initial.map((i) =>
                      i.code === code ? { ...i, quantity: e.target.valueAsNumber } : i,
                    ),
                  )
                }
              />
            )}
          </div>
        );
      })}
    </fieldset>
  );
}
function value(f: FormData, key: string) {
  return String(f.get(key) ?? '');
}
function number(f: FormData, key: string) {
  const v = value(f, key);
  return v.trim() === '' ? NaN : Number(v);
}
function values(f: FormData, key: string) {
  return f.getAll(key).map(String);
}
function validate<T>(schema: z.ZodType<T>, raw: unknown): T {
  const result = schema.safeParse(raw);
  if (!result.success)
    throw new Error(result.error.issues.map((i) => `${i.path.join('.')}: ${i.message}`).join('; '));
  return result.data;
}
function showError(e: unknown) {
  return e instanceof Error && !(e instanceof ApiError) ? e.message : message(e);
}
function CompanyForm({ company, reference }: { company: Company | null; reference: Reference }) {
  const [original, setOriginal] = useState(company);
  const save = useSaveCompany(original);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError('');
    setSuccess(false);
    const f = new FormData(e.currentTarget);
    try {
      const body = validate(companySchema, {
        name: value(f, 'name'),
        description: value(f, 'description'),
        contact_email: value(f, 'contact_email'),
        contact_phone: value(f, 'contact_phone').trim() || null,
        city_ids: values(f, 'city_ids'),
      });
      setOriginal(await save.mutateAsync(body));
      setSuccess(true);
    } catch (e) {
      setError(showError(e));
    }
  }
  return (
    <form className="seller-panel seller-form" onSubmit={(e) => void submit(e)}>
      <TextField
        label="Название компании"
        name="name"
        value={company?.name}
        maxLength={160}
        required
      />
      <Field label="Описание">
        <textarea
          name="description"
          defaultValue={company?.description}
          maxLength={3000}
          rows={4}
        />
      </Field>
      <TextField
        label="Электронная почта"
        name="contact_email"
        value={company?.contact_email}
        type="email"
        required
        maxLength={254}
      />
      <TextField
        label="Телефон (+79991234567)"
        name="contact_phone"
        value={company?.contact_phone ?? ''}
        type="tel"
        maxLength={32}
      />
      <Checks
        label="Города работы"
        name="city_ids"
        selected={company?.city_ids ?? []}
        options={reference.cities.map((c) => [c.id, c.name])}
      />
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      {success && <p role="status">Компания сохранена.</p>}
      <button className="button--primary" disabled={save.isPending}>
        {save.isPending ? 'Сохраняем…' : 'Сохранить компанию'}
      </button>
    </form>
  );
}
export function SellerCompanyPage() {
  const company = useCompany();
  const ref = useReference();
  return (
    <section className="seller-page">
      <Heading title="Моя компания" />
      {company.isPending || ref.isPending ? (
        <Pending />
      ) : company.isError || ref.isError ? (
        <Pending
          error={company.error ?? ref.error}
          retry={() => {
            void company.refetch();
            void ref.refetch();
          }}
        />
      ) : (
        <CompanyForm company={company.data ?? null} reference={ref.data} />
      )}
    </section>
  );
}
function Pagination({
  offset,
  total,
  onChange,
}: {
  offset: number;
  total: number;
  onChange: (value: number) => void;
}) {
  return (
    <div className="seller-actions">
      <button
        className="button--secondary"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - PAGE_SIZE))}
      >
        Назад
      </button>
      <span className="muted">
        {total ? offset + 1 : 0}–{Math.min(offset + PAGE_SIZE, total)} из {total}
      </span>
      <button
        className="button--secondary"
        disabled={offset + PAGE_SIZE >= total || offset + PAGE_SIZE > 10000}
        onClick={() => onChange(offset + PAGE_SIZE)}
      >
        Далее
      </button>
    </div>
  );
}
function ListingList({ kind }: { kind: Kind }) {
  const [offset, setOffset] = useState(0);
  const [status, setStatus] = useState<Status | ''>('');
  const q = useListings(kind, offset, status);
  const ref = useReference();
  return (
    <>
      <div className="seller-actions">
        <Field label="Статус">
          <select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as Status | '');
              setOffset(0);
            }}
          >
            <option value="">Все статусы</option>
            {Object.entries(statusLabels).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </Field>
      </div>
      {q.isPending ? (
        <Pending />
      ) : q.isError ? (
        <Pending error={q.error} retry={() => void q.refetch()} />
      ) : (
        <>
          <div className="seller-list">
            {q.data.items.map((item) => (
              <article key={item.id} className="seller-panel seller-card">
                <div className="seller-actions">
                  <span className="seller-icon">
                    <Icon name={kind === 'venues' ? 'venue' : 'box'} />
                  </span>
                  <span className="tag">{statusLabels[item.status]}</span>
                </div>
                <h2>{item.title}</h2>
                <p className="muted">
                  {cityNames('city_id' in item ? [item.city_id] : item.city_ids, ref.data?.cities)}
                </p>
                <p>
                  {money(item.price_minor)} · {priceUnit(item.price_unit)}
                </p>
                <ButtonLink variant="secondary" to={`/seller/${kind}/${item.id}`}>
                  Открыть <Icon name="arrow" />
                </ButtonLink>
              </article>
            ))}
          </div>
          {q.data.items.length === 0 && (
            <div className="seller-panel">
              <p>Пока ничего нет. Добавьте новое предложение или измените фильтр.</p>
            </div>
          )}
          <Pagination offset={offset} total={q.data.total} onChange={setOffset} />
        </>
      )}
    </>
  );
}
export function SellerListingsPage({ kind }: { kind: Kind }) {
  const company = useCompany();
  return (
    <section className="seller-page">
      <Heading title={kind === 'venues' ? 'Мои площадки' : 'Мои предложения'}>
        {company.data && (
          <ButtonLink to={`/seller/${kind}/new`}>
            Добавить {kind === 'venues' ? 'площадку' : 'предложение'} <Icon name="arrow" />
          </ButtonLink>
        )}
      </Heading>
      {company.isPending ? (
        <Pending />
      ) : company.isError ? (
        <Pending error={company.error} retry={() => void company.refetch()} />
      ) : !company.data ? (
        <CompanyRequired />
      ) : (
        <ListingList kind={kind} />
      )}
    </section>
  );
}
const units = [
  ['item', 'За единицу'],
  ['hour', 'За час'],
  ['day', 'За день'],
  ['person', 'За человека'],
  ['flat', 'За услугу'],
] as const;
function ListingForm({
  kind,
  original,
  company,
  reference,
}: {
  kind: Kind;
  original: Venue | Offer | null;
  company: Company;
  reference: Reference;
}) {
  const navigate = useNavigate();
  const [snapshot, setSnapshot] = useState(original);
  const venue = snapshot && 'capacity' in snapshot ? snapshot : null;
  const offer = snapshot && 'kind' in snapshot ? snapshot : null;
  const saveVenue = useSaveVenue(venue);
  const saveOffer = useSaveOffer(offer);
  const [items, setItems] = useState<Item[]>(venue?.included_items ?? offer?.provides ?? []);
  const [category, setCategory] = useState<S['OfferCategory']>(offer?.category ?? 'av');
  const [error, setError] = useState('');
  const [success, setSuccess] = useState(false);
  const cityOptions = reference.cities
    .filter((c) => company.city_ids.includes(c.id))
    .map((c) => [c.id, c.name] as const);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError('');
    setSuccess(false);
    const f = new FormData(e.currentTarget);
    const base = {
      title: value(f, 'title'),
      description: value(f, 'description'),
      price_minor: minor(value(f, 'price')),
      price_unit: value(f, 'price_unit'),
      power_watts: number(f, 'power_watts'),
    };
    try {
      const saved =
        kind === 'venues'
          ? await saveVenue.mutateAsync(
              validate(venueSchema, {
                ...base,
                city_id: value(f, 'city_id'),
                address: value(f, 'address'),
                capacity: number(f, 'capacity'),
                formats: values(f, 'formats'),
                included_items: items,
                external_catering_allowed: f.has('external_catering_allowed'),
                setup_buffer_minutes: number(f, 'setup'),
                teardown_buffer_minutes: number(f, 'teardown'),
              }),
            )
          : await saveOffer.mutateAsync(
              validate(offerSchema, {
                ...base,
                kind: value(f, 'kind'),
                category,
                city_ids: values(f, 'city_ids'),
                quantity_available: number(f, 'quantity_available'),
                provides: items,
                delivery_minor: minor(value(f, 'delivery')),
                setup_minutes: number(f, 'setup'),
                teardown_minutes: number(f, 'teardown'),
              }),
            );
      setSnapshot(saved);
      setSuccess(true);
      if (!original) void navigate(`/seller/${kind}/${saved.id}`, { replace: true });
    } catch (e) {
      setError(showError(e));
    }
  }
  const busy = saveVenue.isPending || saveOffer.isPending;
  return (
    <form className="seller-panel seller-form" onSubmit={(e) => void submit(e)}>
      <h2>Основная информация</h2>
      <TextField label="Название" name="title" value={snapshot?.title} maxLength={160} required />
      <Field label="Описание">
        <textarea
          name="description"
          defaultValue={snapshot?.description}
          rows={4}
          maxLength={3000}
        />
      </Field>
      {kind === 'venues' ? (
        <>
          <Choice
            label="Город"
            name="city_id"
            value={venue?.city_id ?? cityOptions[0]?.[0] ?? ''}
            options={cityOptions}
          />
          <TextField label="Адрес" name="address" value={venue?.address} maxLength={250} required />
          <NumberField label="Вместимость" name="capacity" value={venue?.capacity ?? 1} min={1} />
          <Checks
            label="Форматы мероприятий"
            name="formats"
            selected={venue?.formats ?? []}
            options={reference.event_formats.map((f) => [f, formats[f]])}
          />
        </>
      ) : (
        <>
          <Choice
            label="Тип предложения"
            name="kind"
            value={offer?.kind ?? 'product'}
            options={[
              ['product', 'Оборудование и товары'],
              ['service', 'Услуга'],
            ]}
          />
          <Field label="Категория">
            <select
              value={category}
              onChange={(e) => {
                const next = e.target.value as S['OfferCategory'];
                setCategory(next);
                setItems((old) => old.filter((i) => categoryCodes[next].includes(i.code)));
              }}
            >
              {Object.entries(categories).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </Field>
          <Checks
            label="Города"
            name="city_ids"
            selected={offer?.city_ids ?? []}
            options={cityOptions}
          />
          <NumberField
            label="Доступное количество"
            name="quantity_available"
            value={offer?.quantity_available ?? 1}
            min={1}
          />
        </>
      )}
      <h2>Стоимость и условия</h2>
      <div className="seller-fields">
        <TextField
          label="Ставка, ₽"
          name="price"
          value={snapshot ? String(snapshot.price_minor / 100) : ''}
          required
        />
        <Choice
          label="Единица тарификации"
          name="price_unit"
          value={snapshot?.price_unit ?? (kind === 'venues' ? 'hour' : 'item')}
          options={
            kind === 'venues' ? units.filter((u) => u[0] === 'hour' || u[0] === 'day') : units
          }
        />
        {kind === 'offers' && (
          <TextField
            label="Доставка, ₽"
            name="delivery"
            value={String((offer?.delivery_minor ?? 0) / 100)}
            required
          />
        )}
        <NumberField
          label="Мощность, Вт"
          name="power_watts"
          value={snapshot?.power_watts ?? 0}
          max={1000000}
        />
        <NumberField
          label="Монтаж, минут"
          name="setup"
          value={venue?.setup_buffer_minutes ?? offer?.setup_minutes ?? 0}
          max={360}
        />
        <NumberField
          label="Демонтаж, минут"
          name="teardown"
          value={venue?.teardown_buffer_minutes ?? offer?.teardown_minutes ?? 0}
          max={360}
        />
      </div>
      {kind === 'venues' && (
        <label className="seller-check">
          <input
            name="external_catering_allowed"
            type="checkbox"
            defaultChecked={venue?.external_catering_allowed ?? false}
          />
          Разрешён внешний кейтеринг
        </label>
      )}
      <ItemEditor
        initial={items}
        codes={kind === 'venues' ? reference.requirement_codes : categoryCodes[category]}
        onChange={setItems}
      />
      {kind === 'offers' && (
        <p className="muted">
          Кейтеринг: отдельная услуга с тарифом за человека. Видеосъёмка: отдельная услуга с
          почасовым тарифом. Количество позиции — 1.
        </p>
      )}
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      {success && <p role="status">Изменения сохранены.</p>}
      <button className="button--primary" disabled={busy}>
        {busy ? 'Сохраняем…' : 'Сохранить'}
      </button>
    </form>
  );
}
function StatusPanel({ kind, item }: { kind: Kind; item: Venue | Offer }) {
  const mutation = useStatus(kind, item.id);
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState(false);
  async function change(status: Status) {
    setError('');
    try {
      await mutation.mutateAsync({ status, version: item.version });
      setConfirm(false);
    } catch (e) {
      setError(message(e));
    }
  }
  return (
    <div className="seller-panel">
      <h2>Публикация</h2>
      <p>Текущий статус: {statusLabels[item.status]}</p>
      <div className="seller-actions">
        {transitions[item.status].map((status) => (
          <button
            key={status}
            className={status === 'published' ? 'button--primary' : 'button--secondary'}
            disabled={mutation.isPending}
            onClick={() => (status === 'archived' ? setConfirm(true) : void change(status))}
          >
            {status === 'published'
              ? 'Опубликовать'
              : status === 'draft'
                ? 'Снять с публикации'
                : 'Архивировать'}
          </button>
        ))}
      </div>
      {confirm && (
        <div className="seller-confirm">
          <p>Архивирование необратимо. Продолжить?</p>
          <div className="seller-actions">
            <button
              className="button--secondary"
              disabled={mutation.isPending}
              onClick={() => void change('archived')}
            >
              Да, архивировать
            </button>
            <button
              className="button--secondary"
              disabled={mutation.isPending}
              onClick={() => setConfirm(false)}
            >
              Отмена
            </button>
          </div>
        </div>
      )}
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
    </div>
  );
}
function CalendarPanel({
  kind,
  item,
  reference,
}: {
  kind: Kind;
  item: Venue | Offer;
  reference: Reference;
}) {
  const [offset, setOffset] = useState(0);
  const q = useIntervals(kind, item.id, offset);
  const add = useAddInterval(kind, item.id);
  const remove = useDeleteInterval(kind, item.id);
  const cities = reference.cities.filter((c) =>
    ('city_id' in item ? [item.city_id] : item.city_ids).includes(c.id),
  );
  const [zone, setZone] = useState(cities[0]?.timezone ?? 'UTC');
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState<string | null>(null);
  const busy = add.isPending || remove.isPending;
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    const start = cityInstant(value(f, 'start'), zone);
    const end = cityInstant(value(f, 'end'), zone);
    setError('');
    if (!start || !end || !intervalValid(start, end)) {
      setError('Укажите однозначный интервал длительностью от 1 минуты до 366 дней.');
      return;
    }
    try {
      await add.mutateAsync({
        starts_at: start,
        ends_at: end,
        status: value(f, 'status') === 'available' ? 'available' : 'unavailable',
      });
      form.reset();
      setOffset(0);
    } catch (e) {
      setError(message(e));
    }
  }
  async function del(interval: Interval) {
    setError('');
    try {
      await remove.mutateAsync(interval);
      setConfirm(null);
      if (q.data?.items.length === 1 && offset > 0) setOffset(offset - PAGE_SIZE);
    } catch (e) {
      setError(message(e));
    }
  }
  return (
    <div className="seller-panel">
      <h2>Календарь доступности</h2>
      <p className="muted">
        Добавляйте интервалы. Даты без явного интервала не означают гарантированную доступность. Для
        предложений интервалы общие для всех городов.
      </p>
      <Field label="Часовой пояс отображения и ввода">
        <select value={zone} onChange={(e) => setZone(e.target.value)}>
          {Array.from(new Set([...cities.map((c) => c.timezone), 'UTC'])).map((z) => (
            <option key={z}>{z}</option>
          ))}
        </select>
      </Field>
      {item.status !== 'archived' && (
        <form className="seller-form seller-calendar-form" onSubmit={(e) => void submit(e)}>
          <div className="seller-fields">
            <Field label="Начало">
              <input type="datetime-local" name="start" required />
            </Field>
            <Field label="Окончание">
              <input type="datetime-local" name="end" required />
            </Field>
            <Choice
              label="Доступность"
              name="status"
              value="unavailable"
              options={[
                ['unavailable', 'Недоступно'],
                ['available', 'Доступно'],
              ]}
            />
          </div>
          <button className="button--primary" disabled={busy}>
            Добавить интервал
          </button>
        </form>
      )}
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      {q.isPending ? (
        <Pending />
      ) : q.isError ? (
        <Pending error={q.error} retry={() => void q.refetch()} />
      ) : (
        <>
          <div className="seller-intervals">
            {q.data.items.map((i) => (
              <div key={i.id} className="seller-interval">
                <div>
                  <strong>{i.status === 'available' ? 'Доступно' : 'Недоступно'}</strong>
                  <p>
                    {displayDate(i.starts_at, zone)} — {displayDate(i.ends_at, zone)}
                  </p>
                </div>
                {item.status !== 'archived' &&
                  (confirm === i.id ? (
                    <div className="seller-actions">
                      <button
                        disabled={busy}
                        className="button--secondary"
                        onClick={() => void del(i)}
                      >
                        Подтвердить удаление
                      </button>
                      <button className="button--secondary" onClick={() => setConfirm(null)}>
                        Отмена
                      </button>
                    </div>
                  ) : (
                    <button
                      className="button--secondary"
                      onClick={() => setConfirm(i.id)}
                      disabled={busy}
                    >
                      Удалить
                    </button>
                  ))}
              </div>
            ))}
          </div>
          {q.data.items.length === 0 && <p className="muted">Интервалы пока не заданы.</p>}
          <Pagination offset={offset} total={q.data.total} onChange={setOffset} />
        </>
      )}
    </div>
  );
}
function ExistingListing({
  kind,
  id,
  company,
  reference,
}: {
  kind: Kind;
  id: string;
  company: Company;
  reference: Reference;
}) {
  const q = useListing(kind, id);
  if (q.isPending) return <Pending />;
  if (q.isError) return <Pending error={q.error} retry={() => void q.refetch()} />;
  return (
    <>
      <StatusPanel kind={kind} item={q.data} />
      {q.data.status === 'archived' ? (
        <div className="seller-panel">
          <h2>{q.data.title}</h2>
          <p>Объект архивирован. Редактирование недоступно.</p>
        </div>
      ) : (
        <ListingForm kind={kind} original={q.data} company={company} reference={reference} />
      )}
      <CalendarPanel kind={kind} item={q.data} reference={reference} />
      <Link to={`/seller/${kind}`}>Вернуться к списку</Link>
    </>
  );
}
export function SellerListingPage({ kind, create = false }: { kind: Kind; create?: boolean }) {
  const { id } = useParams();
  const company = useCompany();
  const ref = useReference();
  return (
    <section className="seller-page">
      <Heading title={`${create ? 'Создание' : 'Управление'} ${listingName(kind)}`} />
      {company.isPending || ref.isPending ? (
        <Pending />
      ) : company.isError || ref.isError ? (
        <Pending
          error={company.error ?? ref.error}
          retry={() => {
            void company.refetch();
            void ref.refetch();
          }}
        />
      ) : !company.data ? (
        <CompanyRequired />
      ) : create ? (
        <ListingForm kind={kind} original={null} company={company.data} reference={ref.data} />
      ) : id ? (
        <ExistingListing kind={kind} id={id} company={company.data} reference={ref.data} />
      ) : (
        <p role="alert">Не указан идентификатор.</p>
      )}
    </section>
  );
}
