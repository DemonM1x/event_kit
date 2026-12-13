import { useRef, useState } from 'react';
import { useForm } from 'react-hook-form';
import { useNavigate } from 'react-router';
import { ApiError, errorMessage } from '@/api/errors';
import { formats, requirements } from '@/features/catalog/utils/labels';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';
import { useSaveEvent } from '../api/queries';
import {
  eventPayload,
  eventTypes,
  initialFields,
  priorities,
  startInstant,
  stepFields,
  validateFields,
} from '../utils/form';
import type { EventFields, EventRead, FieldIssues, Reference, Requirement } from '../utils/form';
import { localDateTime } from '../utils/time';
import { EventSummary } from './EventSummary';

const steps = ['Основное', 'Дата и бюджет', 'Требования', 'Проверка'] as const;
const fieldNames = stepFields.flat() as (keyof EventFields)[];
function stepFor(field: keyof EventFields) {
  const index = stepFields.findIndex((group) =>
    (group as readonly (keyof EventFields)[]).includes(field),
  );
  return index < 0 ? 3 : index;
}

export function EventWizard({
  reference,
  event,
  reload,
}: {
  reference: Reference;
  event?: EventRead;
  reload?: () => Promise<void>;
}) {
  // Pin the original version for the lifetime of the edit. A background refetch
  // must never silently replace the version associated with unsaved edits.
  const [original] = useState(event);
  const [step, setStep] = useState(0);
  const [conflict, setConflict] = useState(false);
  const [reloading, setReloading] = useState(false);
  const [serverError, setServerError] = useState('');
  const saving = useRef(false);
  const navigate = useNavigate();
  const save = useSaveEvent(original);
  const {
    register,
    watch,
    getValues,
    setValue,
    setError,
    clearErrors,
    formState: { errors },
  } = useForm<EventFields>({
    defaultValues: initialFields(reference, original),
    shouldUnregister: false,
  });
  const fields = watch();
  const city = reference.cities.find((c) => c.id === fields.city_id);
  const type = reference.event_types.find((t) => t === fields.event_type);
  const allowedFormats = type ? (reference.allowed_formats[type] ?? []) : [];
  const back = original ? `/customer/events/${original.id}` : '/customer/events';
  const busy = save.isPending || reloading;
  const errorFor = (name: keyof EventFields) => errors[name]?.message;
  function errorText(name: keyof EventFields) {
    const message = errorFor(name);
    return typeof message === 'string' ? (
      <span id={`event-${name}-error`} className="field-error" role="alert">
        {message}
      </span>
    ) : null;
  }
  function applyIssues(issues: FieldIssues, onlyStep?: number) {
    const affected = fieldNames.filter(
      (field) => issues[field] && (onlyStep === undefined || stepFor(field) === onlyStep),
    );
    for (const field of affected) setError(field, { type: 'validation', message: issues[field] });
    if (affected.length && onlyStep === undefined) setStep(Math.min(...affected.map(stepFor)));
    return affected.length > 0;
  }
  function changeCity(next: string) {
    const previous = getValues();
    const nextCity = reference.cities.find((c) => c.id === next);
    const instant = startInstant(previous, reference, original);
    setValue('city_id', next, { shouldDirty: true });
    // Preserve the actual start instant when changing its display timezone.
    if (instant && nextCity)
      setValue('local_start', localDateTime(instant, nextCity.timezone), { shouldDirty: true });
    else if (previous.local_start && previous.city_id !== next)
      setValue('local_start', '', { shouldDirty: true });
    clearErrors(['city_id', 'local_start']);
  }
  function changeType(next: string) {
    setValue('event_type', next, { shouldDirty: true });
    const validType = reference.event_types.find((t) => t === next);
    if (!validType || !reference.allowed_formats[validType]?.some((f) => f === getValues('format')))
      setValue('format', '', { shouldDirty: true });
    clearErrors(['event_type', 'format']);
  }
  function changeRequirement(code: Requirement['code'], priority: Requirement['priority'] | '') {
    const remaining = getValues('requirements').filter((r) => r.code !== code);
    setValue('requirements', priority ? [...remaining, { code, priority }] : remaining, {
      shouldDirty: true,
    });
    clearErrors('requirements');
  }
  async function submit() {
    if (busy || conflict || saving.current) return;
    clearErrors();
    setServerError('');
    const values = getValues();
    if (step < 3) {
      if (!applyIssues(validateFields(values, reference, original), step)) setStep((s) => s + 1);
      return;
    }
    const result = eventPayload(values, reference, original);
    if (!result.body) {
      applyIssues(result.issues);
      return;
    }
    saving.current = true;
    try {
      const saved = await save.mutateAsync(result.body);
      void navigate(`/customer/events/${saved.id}`, { replace: true });
    } catch (error) {
      if (original && error instanceof ApiError && error.status === 409) {
        setConflict(true);
        setServerError(
          'Мероприятие изменилось в другой вкладке или сессии. Ваши правки пока сохранены в форме. Загрузите актуальную версию перед повторным редактированием.',
        );
        return;
      }
      if (error instanceof ApiError) {
        const issues: FieldIssues = {};
        for (const detail of error.details) {
          const path = detail.field.replace(/^body\./, '');
          const name =
            path === 'starts_at'
              ? 'local_start'
              : path === 'budget_minor'
                ? 'budget'
                : path.startsWith('requirements')
                  ? 'requirements'
                  : fieldNames.find((f) => f === path);
          if (name) issues[name] = detail.message;
        }
        applyIssues(issues);
      }
      setServerError(errorMessage(error));
    } finally {
      saving.current = false;
    }
  }
  async function reloadOriginal() {
    if (!reload) return;
    setReloading(true);
    try {
      await reload();
    } catch (error) {
      setServerError(errorMessage(error));
    } finally {
      setReloading(false);
    }
  }
  const review = step === 3 ? eventPayload(fields, reference, original) : null;
  // Keep the pinned version even when the parent query updates in the background.
  // The explicit reload action remounts this form with fresh defaults.
  const inputProps = (name: keyof EventFields) => ({
    id: `event-${name}`,
    'aria-invalid': !!errorFor(name),
    'aria-describedby': errorFor(name) ? `event-${name}-error` : undefined,
  });
  return (
    <section className="events-page" aria-labelledby="event-wizard-title">
      <ButtonLink to={back} variant="secondary">
        ← {original ? 'К мероприятию' : 'Мои мероприятия'}
      </ButtonLink>
      <div className="event-heading">
        <p className="eyebrow">Конструктор мероприятия</p>
        <h1 id="event-wizard-title">
          {original ? 'Редактирование мероприятия' : 'Создание мероприятия'}
        </h1>
        <p className="intro">
          Четыре простых шага. Сохраните параметры события, чтобы позднее подобрать подходящий
          комплект.
        </p>
      </div>
      <ol className="event-progress" aria-label="Шаги конструктора">
        {steps.map((label, index) => (
          <li
            key={label}
            className={index <= step ? 'is-reached' : ''}
            aria-current={index === step ? 'step' : undefined}
          >
            <span className="event-progress-track" />
            <span>
              {index + 1}. {label}
            </span>
          </li>
        ))}
      </ol>
      <form
        className="event-panel event-form"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <fieldset disabled={busy || conflict} className="event-fieldset">
          <div className="event-step-content" key={step}>
            {step === 0 && (
              <>
                <h2>Расскажите о событии</h2>
                <p className="muted">Укажите название, город, тип и формат мероприятия.</p>
                <div className="event-fields">
                  <div className="event-field event-span">
                    <label htmlFor="event-title">Название мероприятия</label>
                    <input
                      {...inputProps('title')}
                      {...register('title')}
                      maxLength={120}
                      placeholder="Например, деловая конференция"
                    />
                    {errorText('title')}
                  </div>
                  <div className="event-field">
                    <label htmlFor="event-city_id">Город</label>
                    <select
                      {...inputProps('city_id')}
                      value={fields.city_id}
                      onChange={(e) => changeCity(e.target.value)}
                    >
                      <option value="">Выберите город</option>
                      {reference.cities.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                    {errorText('city_id')}
                  </div>
                  <div className="event-field">
                    <label htmlFor="event-event_type">Тип мероприятия</label>
                    <select
                      {...inputProps('event_type')}
                      value={fields.event_type}
                      onChange={(e) => changeType(e.target.value)}
                    >
                      <option value="">Выберите тип</option>
                      {reference.event_types.map((t) => (
                        <option key={t} value={t}>
                          {eventTypes[t]}
                        </option>
                      ))}
                    </select>
                    {errorText('event_type')}
                  </div>
                  <div className="event-field event-span">
                    <label htmlFor="event-format">Формат события</label>
                    <select
                      {...inputProps('format')}
                      value={fields.format}
                      onChange={(e) => {
                        setValue('format', e.target.value, { shouldDirty: true });
                        clearErrors('format');
                      }}
                      disabled={!type || busy || conflict}
                    >
                      <option value="">Выберите формат</option>
                      {allowedFormats.map((f) => (
                        <option key={f} value={f}>
                          {formats[f]}
                        </option>
                      ))}
                    </select>
                    {errorText('format')}
                  </div>
                </div>
              </>
            )}
            {step === 1 && (
              <>
                <h2>Дата и бюджет</h2>
                <p className="muted">
                  Время указывается в часовом поясе города мероприятия
                  {city ? `: ${city.name} (${city.timezone})` : ''}.
                </p>
                <div className="event-fields">
                  <div className="event-field">
                    <label htmlFor="event-local_start">Дата и время начала</label>
                    <input
                      {...inputProps('local_start')}
                      {...register('local_start')}
                      type="datetime-local"
                      step={60}
                    />
                    {errorText('local_start')}
                  </div>
                  <div className="event-field">
                    <label htmlFor="event-duration_minutes">Длительность, мин.</label>
                    <input
                      {...inputProps('duration_minutes')}
                      {...register('duration_minutes')}
                      type="number"
                      min={60}
                      max={1440}
                      step={30}
                    />
                    {errorText('duration_minutes')}
                  </div>
                  <div className="event-field">
                    <label htmlFor="event-guests_count">Количество гостей</label>
                    <input
                      {...inputProps('guests_count')}
                      {...register('guests_count')}
                      type="number"
                      min={1}
                      max={1000}
                      step={1}
                      placeholder="60"
                    />
                    {errorText('guests_count')}
                  </div>
                  <div className="event-field">
                    <label htmlFor="event-budget">Бюджет, ₽</label>
                    <input
                      {...inputProps('budget')}
                      {...register('budget')}
                      inputMode="decimal"
                      placeholder="150000"
                    />
                    {errorText('budget')}
                  </div>
                </div>
              </>
            )}
            {step === 2 && (
              <>
                <h2>Что вам понадобится?</h2>
                <p className="muted">
                  Укажите обязательные и желательные требования. Можно оставить список пустым:
                  базовые потребности система определит при подборе.
                </p>
                <div
                  className="event-requirements"
                  aria-describedby={
                    errorFor('requirements') ? 'event-requirements-error' : undefined
                  }
                >
                  {reference.requirement_codes.map((code) => (
                    <div className="event-requirement" key={code}>
                      <label htmlFor={`requirement-${code}`}>{requirements[code]}</label>
                      <select
                        id={`requirement-${code}`}
                        value={fields.requirements.find((r) => r.code === code)?.priority ?? ''}
                        onChange={(e) => {
                          const priority = e.target.value;
                          if (priority === '' || priority === 'required' || priority === 'optional')
                            changeRequirement(code, priority);
                        }}
                      >
                        <option value="">Не указано</option>
                        <option value="required">{priorities.required}</option>
                        <option value="optional">{priorities.optional}</option>
                      </select>
                    </div>
                  ))}
                </div>
                {errorText('requirements')}
              </>
            )}
            {step === 3 && (
              <>
                <p className="eyebrow">Проверьте параметры</p>
                <h2>{fields.title}</h2>
                {review?.body ? (
                  <EventSummary event={review.body} reference={reference} />
                ) : (
                  <p className="field-error" role="alert">
                    Некоторые параметры требуют проверки. Вернитесь к предыдущим шагам.
                  </p>
                )}
                <p className="muted">
                  Сохранение мероприятия не является бронированием или отправкой заявки.
                </p>
              </>
            )}
          </div>
          <div className="event-form-actions">
            <button
              className="button--secondary"
              type="button"
              disabled={step === 0 || busy}
              onClick={() => {
                clearErrors();
                setStep((s) => s - 1);
              }}
            >
              ← Назад
            </button>
            <button type="submit" className="button--primary" disabled={busy || conflict}>
              {busy
                ? 'Сохраняем…'
                : step < 3
                  ? 'Продолжить'
                  : original
                    ? 'Сохранить изменения'
                    : 'Создать мероприятие'}
              <Icon name="arrow" />
            </button>
          </div>
        </fieldset>
        {serverError && (
          <p className="field-error layout-error" role="alert">
            {serverError}
          </p>
        )}
        {conflict && reload && (
          <button
            type="button"
            className="button--secondary"
            disabled={reloading}
            onClick={() => void reloadOriginal()}
          >
            {reloading ? 'Загружаем…' : 'Загрузить актуальную версию (сбросить правки)'}
          </button>
        )}
      </form>
    </section>
  );
}
