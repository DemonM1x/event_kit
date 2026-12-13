import { useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { ApiError, errorMessage } from '@/api/errors';
import { useAuth } from '@/features/auth/context';
import { money, priceUnit, cityNames } from '@/features/catalog/utils/labels';
import { useReference } from '@/features/catalog/api/queries';
import { useEvent } from '@/features/events/api/queries';
import { displayDate } from '@/features/events/utils/time';
import { useRun } from '@/features/recommendations/api/queries';
import { Availability } from '@/features/recommendations/components/RecommendationState';
import { strategies, type Bundle, type Run } from '@/features/recommendations/utils/model';
import { useCurrentTime } from '@/features/recommendations/utils/useCurrentTime';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';
import { useCompany } from '@/features/seller/api';
import {
  useCustomerInquiries,
  useSellerInquiries,
  useCustomerInquiry,
  useSellerInquiry,
  useCreateInquiry,
  useCancelInquiry,
  useDecideInquiry,
} from './api';
import {
  canCancel,
  canRequest,
  createAttempt,
  inquiryBody,
  validateContact,
  statuses,
  itemStatuses,
  PAGE_SIZE,
  MAX_OFFSET,
  type Inquiry,
  type SellerInquiry,
  type InquiryStatus,
  type ItemStatus,
  type CostLine,
  type ContactFields,
  type CreateAttempt,
} from './model';
import type { EventRead } from '@/features/events/utils/form';

function Loading() {
  return (
    <section className="event-panel event-state" role="status">
      <span className="event-icon">
        <Icon name="box" />
      </span>
      <p>Загружаем заявки…</p>
      <div className="event-loading-line" aria-hidden="true" />
    </section>
  );
}
function message(error: unknown) {
  if (error instanceof ApiError) {
    if (error.code === 'STALE_RECOMMENDATION')
      return 'Условия или мероприятие изменились. Сформируйте новый подбор.';
    if (error.code === 'REQUEST_IN_PROGRESS')
      return 'Запрос ещё обрабатывается. Повторите отправку с теми же данными.';
    if (error.code === 'VERSION_CONFLICT' || error.code === 'INVALID_TRANSITION')
      return 'Статус заявки изменился. Обновите данные и проверьте доступные действия.';
    if (error.status === 409)
      return 'Действие сейчас недоступно. Проверьте историю заявок и актуальность данных.';
    if (error.status === 404) return 'Данные не найдены или недоступны вашему аккаунту.';
  }
  return errorMessage(error);
}
function Failure({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div className="event-panel iq-error" role="alert">
      <h2>Не удалось выполнить запрос</h2>
      <p>{message(error)}</p>
      {error instanceof ApiError && error.requestId && (
        <p className="muted">Код запроса: {error.requestId}</p>
      )}
      {retry && (
        <button className="button--secondary" type="button" onClick={retry}>
          Повторить
        </button>
      )}
    </div>
  );
}
function Header({
  title,
  description,
  seller = false,
}: {
  title: string;
  description: string;
  seller?: boolean;
}) {
  return (
    <header className="event-heading iq-heading">
      <p className="eyebrow">{seller ? 'Кабинет поставщика' : 'Кабинет заказчика'}</p>
      <h1>{title}</h1>
      <p className="intro">{description}</p>
    </header>
  );
}
function Status({ value }: { value: InquiryStatus }) {
  return <span className={`iq-status iq-status--${value}`}>{statuses[value]}</span>;
}
function Lines({ lines }: { lines: CostLine[] }) {
  return (
    <ul className="iq-lines">
      {lines.map((line, index) => (
        <li key={`${line.listing_type}:${line.listing_id}:${index}`}>
          <div className="iq-row">
            <strong>{line.title}</strong>
            <strong>{money(line.total_minor)}</strong>
          </div>
          <p className="muted">
            {line.listing_type === 'venue' ? 'Площадка' : 'Предложение'} ·{' '}
            {money(line.unit_price_minor)} {priceUnit(line.price_unit)} · Количество:{' '}
            {line.quantity} · Единиц тарификации: {line.billing_units}
          </p>
          {line.delivery_minor > 0 && (
            <p className="muted">Доставка включена: {money(line.delivery_minor)}</p>
          )}
          <Availability value={line.availability} />
        </li>
      ))}
    </ul>
  );
}
function Paging({
  total,
  offset,
  change,
}: {
  total: number;
  offset: number;
  change: (value: number) => void;
}) {
  if (total <= PAGE_SIZE && !offset) return null;
  return (
    <nav className="event-pagination" aria-label="Страницы заявок">
      <button
        type="button"
        className="button--secondary"
        disabled={!offset}
        onClick={() => change(offset - PAGE_SIZE)}
      >
        ← Назад
      </button>
      <span>Страница {offset / PAGE_SIZE + 1}</span>
      <button
        type="button"
        className="button--secondary"
        disabled={offset + PAGE_SIZE >= total || offset + PAGE_SIZE > MAX_OFFSET}
        onClick={() => change(offset + PAGE_SIZE)}
      >
        Далее →
      </button>
    </nav>
  );
}
function Empty({ seller = false }: { seller?: boolean }) {
  return (
    <section className="event-panel event-state">
      <span className="event-icon">
        <Icon name="box" />
      </span>
      <h2>Заявок пока нет</h2>
      <p>
        {seller
          ? 'Новые заявки на ваши предложения появятся здесь.'
          : 'Отправьте заявку из результатов подбора или измените фильтр.'}
      </p>
      {!seller && <ButtonLink to="/customer/events">Мои мероприятия</ButtonLink>}
    </section>
  );
}
export function CustomerInquiriesPage() {
  const [offset, setOffset] = useState(0);
  const [status, setStatus] = useState<InquiryStatus | ''>('');
  const query = useCustomerInquiries(offset, status);
  return (
    <section className="iq-page">
      <ButtonLink to="/customer" variant="secondary">
        ← Личный кабинет
      </ButtonLink>
      <Header
        title="Мои заявки"
        description="Следите за ответами поставщиков по выбранным комплектам."
      />
      <div className="event-panel iq-filter">
        <label>
          Статус заявки
          <select
            value={status}
            onChange={(event) => {
              setStatus(event.target.value as InquiryStatus | '');
              setOffset(0);
            }}
          >
            <option value="">Все статусы</option>
            {Object.entries(statuses).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <button
          className="button--secondary"
          type="button"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          Обновить
        </button>
      </div>
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <Failure error={query.error} retry={() => void query.refetch()} />
      ) : (
        <>
          {query.data.items.length ? (
            <div className="iq-list">
              {query.data.items.map((item) => (
                <article className="event-panel iq-list-card" key={item.id}>
                  <div className="iq-row">
                    <span className="muted">{displayDate(item.created_at)}</span>
                    <Status value={item.status} />
                  </div>
                  <h2>
                    {item.items
                      .flatMap((group) => group.lines)
                      .find((line) => line.listing_type === 'venue')?.title ??
                      'Комплект мероприятия'}
                  </h2>
                  <p className="muted">Поставщиков: {item.items.length}</p>
                  <div className="iq-row">
                    <strong className="iq-amount">{money(item.total_minor)}</strong>
                    <ButtonLink to={`/customer/inquiries/${item.id}`} variant="secondary">
                      Открыть <Icon name="arrow" />
                    </ButtonLink>
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <Empty />
          )}
          <Paging total={query.data.total} offset={offset} change={setOffset} />
        </>
      )}
    </section>
  );
}
export function SellerInquiriesPage() {
  const company = useCompany();
  return (
    <section className="iq-page">
      <ButtonLink to="/seller" variant="secondary">
        ← Личный кабинет
      </ButtonLink>
      <Header
        seller
        title="Входящие заявки"
        description="Просматривайте запросы заказчиков и отвечайте за позиции вашей компании."
      />
      {company.isPending ? (
        <Loading />
      ) : company.isError ? (
        <Failure error={company.error} retry={() => void company.refetch()} />
      ) : !company.data ? (
        <section className="event-panel event-state">
          <h2>Сначала создайте компанию</h2>
          <p>Входящие заявки привязаны к компании поставщика.</p>
          <ButtonLink to="/seller/company">Моя компания</ButtonLink>
        </section>
      ) : (
        <SellerList />
      )}
    </section>
  );
}
function SellerList() {
  const [offset, setOffset] = useState(0);
  const [status, setStatus] = useState<ItemStatus | ''>('');
  const query = useSellerInquiries(offset, status);
  return (
    <>
      <div className="event-panel iq-filter">
        <label>
          Статус заявки
          <select
            value={status}
            onChange={(event) => {
              setStatus(event.target.value as ItemStatus | '');
              setOffset(0);
            }}
          >
            <option value="">Все статусы</option>
            {Object.entries(itemStatuses).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <button
          className="button--secondary"
          type="button"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          Обновить
        </button>
      </div>
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <Failure error={query.error} retry={() => void query.refetch()} />
      ) : (
        <>
          {query.data.items.length ? (
            <div className="iq-list">
              {query.data.items.map((item) => (
                <article className="event-panel iq-list-card" key={item.id}>
                  <div className="iq-row">
                    <span className="muted">{displayDate(item.event_summary.starts_at)}</span>
                    <Status value={item.status} />
                  </div>
                  <h2>{item.event_summary.title}</h2>
                  <p className="muted">
                    Гостей: {item.event_summary.guests_count} · Позиций: {item.lines.length}
                  </p>
                  <ButtonLink to={`/seller/inquiries/${item.id}`} variant="secondary">
                    Открыть <Icon name="arrow" />
                  </ButtonLink>
                </article>
              ))}
            </div>
          ) : (
            <Empty seller />
          )}
          <Paging total={query.data.total} offset={offset} change={setOffset} />
        </>
      )}
    </>
  );
}
export function CustomerInquiryPage() {
  const { id = '' } = useParams();
  const query = useCustomerInquiry(id);
  return (
    <section className="iq-page">
      <ButtonLink to="/customer/inquiries" variant="secondary">
        ← Мои заявки
      </ButtonLink>
      <Header title="Детали заявки" description="Сохранённая смета и статусы поставщиков." />
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <Failure error={query.error} retry={() => void query.refetch()} />
      ) : (
        <CustomerDetail
          key={query.data.id}
          inquiry={query.data}
          fetching={query.isFetching}
          refresh={() => void query.refetch()}
        />
      )}
    </section>
  );
}
function CustomerDetail({
  inquiry,
  fetching,
  refresh,
}: {
  inquiry: Inquiry;
  fetching: boolean;
  refresh: () => void;
}) {
  const mutation = useCancelInquiry(inquiry.id);
  const [confirmVersion, setConfirmVersion] = useState<number | null>(null);
  const pending = mutation.isPending;
  const submit = () => {
    if (
      confirmVersion === null ||
      pending ||
      fetching ||
      confirmVersion !== inquiry.version ||
      !canCancel(inquiry)
    )
      return;
    mutation.mutate(confirmVersion, { onSuccess: () => setConfirmVersion(null) });
  };
  return (
    <>
      <section className="event-panel iq-summary">
        <div className="iq-row">
          <Status value={inquiry.status} />
          <button
            type="button"
            className="button--secondary"
            disabled={fetching || pending}
            onClick={refresh}
          >
            Обновить статус
          </button>
        </div>
        <h2 className="iq-amount">{money(inquiry.total_minor)}</h2>
        <p className="muted">
          Создана: {displayDate(inquiry.created_at)} · Обновлена: {displayDate(inquiry.updated_at)}
        </p>
        <p className="muted iq-id">Номер заявки: {inquiry.id}</p>
        <ButtonLink variant="secondary" to={`/customer/events/${inquiry.event_id}`}>
          К мероприятию
        </ButtonLink>
        <p>
          Заявка не является оплатой или гарантированным бронированием. Условия согласуются с
          поставщиками.
        </p>
      </section>
      <h2 className="iq-section-title">Ответы поставщиков</h2>
      <div className="iq-list">
        {inquiry.items.map((item, index) => (
          <article className="event-panel iq-list-card" key={item.id}>
            <div className="iq-row">
              <h3>Поставщик {index + 1}</h3>
              <Status value={item.status} />
            </div>
            <p className="muted iq-id">Компания: {item.company_id}</p>
            <Lines lines={item.lines} />
            {item.response_message && (
              <div className="iq-message">
                <strong>Ответ поставщика</strong>
                <p>{item.response_message}</p>
              </div>
            )}
            <p className="muted">Обновлено: {displayDate(item.updated_at)}</p>
          </article>
        ))}
      </div>
      <section className="event-panel iq-danger-zone">
        <h2>Управление заявкой</h2>
        {canCancel(inquiry) ? (
          <>
            <p>Отменить можно только до принятия хотя бы одним поставщиком.</p>
            {confirmVersion !== null ? (
              <div className="iq-confirm">
                <p>
                  {confirmVersion !== inquiry.version
                    ? 'Версия заявки изменилась. Отмените подтверждение и проверьте новые данные.'
                    : 'Отменить все ожидающие позиции? Это действие необратимо.'}
                </p>
                <div className="event-actions">
                  <button
                    className="button--secondary iq-danger"
                    type="button"
                    disabled={
                      pending ||
                      fetching ||
                      confirmVersion !== inquiry.version ||
                      mutation.isSuccess
                    }
                    onClick={submit}
                  >
                    {pending ? 'Отменяем…' : 'Подтвердить отмену'}
                  </button>
                  <button
                    type="button"
                    className="button--secondary"
                    disabled={pending}
                    onClick={() => {
                      setConfirmVersion(null);
                      mutation.reset();
                    }}
                  >
                    Назад
                  </button>
                </div>
              </div>
            ) : (
              <button
                type="button"
                className="button--secondary iq-danger"
                disabled={pending || fetching || mutation.isSuccess}
                onClick={() => {
                  mutation.reset();
                  setConfirmVersion(inquiry.version);
                }}
              >
                Отменить заявку
              </button>
            )}
          </>
        ) : (
          <p className="muted">
            Отмена недоступна: нет ожидающих позиций или поставщик уже принял заявку.
          </p>
        )}
        {mutation.error && <Failure error={mutation.error} />}
      </section>
    </>
  );
}
export function SellerInquiryPage() {
  const { id = '' } = useParams();
  const query = useSellerInquiry(id);
  return (
    <section className="iq-page">
      <ButtonLink to="/seller/inquiries" variant="secondary">
        ← Входящие заявки
      </ButtonLink>
      <Header
        seller
        title="Обработка заявки"
        description="Проверьте параметры мероприятия, позиции и контакты заказчика."
      />
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <Failure error={query.error} retry={() => void query.refetch()} />
      ) : (
        <SellerDetail
          key={query.data.id}
          item={query.data}
          fetching={query.isFetching}
          refresh={() => void query.refetch()}
        />
      )}
    </section>
  );
}
function SellerDetail({
  item,
  fetching,
  refresh,
}: {
  item: SellerInquiry;
  fetching: boolean;
  refresh: () => void;
}) {
  const mutation = useDecideInquiry(item.id);
  const reference = useReference();
  const [response, setResponse] = useState('');
  const [decision, setDecision] = useState<{
    status: 'accepted' | 'rejected';
    version: number;
  } | null>(null);
  const pending = mutation.isPending;
  const submit = () => {
    if (
      !decision ||
      decision.version !== item.version ||
      item.status !== 'pending' ||
      response.length > 1000 ||
      pending ||
      fetching
    )
      return;
    mutation.mutate(
      {
        version: decision.version,
        body: { status: decision.status, response_message: response.trim() || null },
      },
      { onSuccess: () => setDecision(null) },
    );
  };
  const summary = item.event_summary;
  const city = reference.data?.cities.find((city) => city.id === summary.city_id);
  return (
    <>
      <section className="event-panel iq-summary">
        <div className="iq-row">
          <Status value={item.status} />
          <button
            type="button"
            className="button--secondary"
            disabled={pending || fetching}
            onClick={refresh}
          >
            Обновить статус
          </button>
        </div>
        <h2>{summary.title}</h2>
        <p>
          {cityNames([summary.city_id], reference.data?.cities)} · {summary.guests_count} гостей
        </p>
        <p>
          Начало: {displayDate(summary.starts_at, city?.timezone)}
          <br />
          Окончание: {displayDate(summary.ends_at, city?.timezone)}
        </p>
        <p className="muted iq-id">Номер заявки: {item.inquiry_id}</p>
      </section>
      <div className="iq-detail-grid">
        <article className="event-panel iq-summary">
          <h2>Ваши позиции</h2>
          <Lines lines={item.lines} />
          <p className="muted">Смета сохранена на момент отправки заявки.</p>
        </article>
        <aside className="event-panel iq-summary">
          <h2>Контакты заказчика</h2>
          <p>
            <strong>{item.contact_name}</strong>
          </p>
          <p className="iq-id">
            <a href={`mailto:${item.contact_email}`}>{item.contact_email}</a>
          </p>
          {item.contact_phone && (
            <p>
              <a href={`tel:${item.contact_phone}`}>{item.contact_phone}</a>
            </p>
          )}
          {item.message && (
            <div className="iq-message">
              <strong>Комментарий заказчика</strong>
              <p>{item.message}</p>
            </div>
          )}
        </aside>
      </div>
      <section className="event-panel iq-summary">
        <h2>Ответ на заявку</h2>
        {item.status === 'pending' ? (
          <>
            <label className="iq-field">
              Комментарий поставщика (необязательно)
              <textarea
                rows={4}
                maxLength={1000}
                value={response}
                disabled={pending || decision !== null || mutation.isSuccess}
                onChange={(event) => setResponse(event.target.value)}
              />
            </label>
            {decision ? (
              <div className="iq-confirm">
                <p>
                  {decision.version !== item.version
                    ? 'Данные изменились. Вернитесь назад и проверьте актуальные условия.'
                    : decision.status === 'accepted'
                      ? 'Принять все позиции вашей компании? Решение нельзя отменить через этот интерфейс.'
                      : 'Отклонить все позиции вашей компании? Решение необратимо.'}
                </p>
                <div className="event-actions">
                  <button
                    type="button"
                    className={
                      decision.status === 'accepted'
                        ? 'button--primary'
                        : 'button--secondary iq-danger'
                    }
                    disabled={
                      pending || fetching || decision.version !== item.version || mutation.isSuccess
                    }
                    onClick={submit}
                  >
                    {pending ? 'Отправляем…' : 'Подтвердить решение'}
                  </button>
                  <button
                    type="button"
                    className="button--secondary"
                    disabled={pending}
                    onClick={() => {
                      setDecision(null);
                      mutation.reset();
                    }}
                  >
                    Назад
                  </button>
                </div>
              </div>
            ) : (
              <div className="iq-row">
                <button
                  type="button"
                  className="button--primary"
                  disabled={pending || fetching || mutation.isSuccess}
                  onClick={() => {
                    mutation.reset();
                    setDecision({ status: 'accepted', version: item.version });
                  }}
                >
                  Принять заявку
                </button>
                <button
                  type="button"
                  className="button--secondary iq-danger"
                  disabled={pending || fetching || mutation.isSuccess}
                  onClick={() => {
                    mutation.reset();
                    setDecision({ status: 'rejected', version: item.version });
                  }}
                >
                  Отклонить заявку
                </button>
              </div>
            )}
          </>
        ) : (
          <>
            <p>Заявка уже обработана. Изменение решения недоступно.</p>
            {item.response_message && (
              <div className="iq-message">
                <strong>Ваш ответ</strong>
                <p>{item.response_message}</p>
              </div>
            )}
          </>
        )}
        {mutation.error && <Failure error={mutation.error} />}
      </section>
    </>
  );
}
export function InquiryCreatePage() {
  const { id = '', runId = '', bundleId = '' } = useParams();
  const event = useEvent(id);
  const run = useRun(id, runId);
  const { user } = useAuth();
  if (event.isPending || run.isPending) return <Loading />;
  if (event.isError) return <Failure error={event.error} retry={() => void event.refetch()} />;
  if (run.isError) return <Failure error={run.error} retry={() => void run.refetch()} />;
  const bundle = run.data.bundles.find((item) => item.id === bundleId);
  return (
    <section className="iq-page">
      <ButtonLink to={`/customer/events/${id}/recommendations/${runId}`} variant="secondary">
        ← К результатам подбора
      </ButtonLink>
      <Header
        title="Отправить заявку"
        description="Один запрос на весь комплект. Каждый поставщик получит только свои позиции."
      />
      {!bundle || !user ? (
        <section className="event-panel event-state" role="alert">
          <h2>Комплект недоступен</h2>
          <ButtonLink to={`/customer/events/${id}/recommendations`}>Новый подбор</ButtonLink>
        </section>
      ) : (
        <CreateForm
          key={`${user.id}:${id}:${runId}:${bundleId}`}
          event={event.data}
          run={run.data}
          bundle={bundle}
          initial={{ name: user.name, email: user.email, phone: '', message: '' }}
        />
      )}
    </section>
  );
}
function CreateForm({
  event,
  run,
  bundle,
  initial,
}: {
  event: EventRead;
  run: Run;
  bundle: Bundle;
  initial: ContactFields;
}) {
  const navigate = useNavigate();
  const mutation = useCreateInquiry(event.id);
  const now = useCurrentTime();
  const serverStale =
    mutation.error instanceof ApiError && mutation.error.code === 'STALE_RECOMMENDATION';
  const valid = !serverStale && canRequest(run, bundle, event.version, event.starts_at, now);
  const [fields, setFields] = useState(initial);
  const [validation, setValidation] = useState('');
  const attempt = useRef<CreateAttempt | null>(null);
  const inFlight = useRef(false);
  const [uncertain, setUncertain] = useState(false);
  const [done, setDone] = useState(false);
  const busy = mutation.isPending || done;
  const submit = (ev: FormEvent<HTMLFormElement>) => {
    ev.preventDefault();
    if (inFlight.current || busy || (!valid && !uncertain)) return;
    const error = validateContact(fields);
    if (error) {
      setValidation(error);
      return;
    }
    setValidation('');
    const next = createAttempt(attempt.current, inquiryBody(fields, run.id, bundle.id), () =>
      crypto.randomUUID(),
    );
    attempt.current = next;
    inFlight.current = true;
    mutation.mutate(next, {
      onSuccess: (inquiry) => {
        setDone(true);
        void navigate(`/customer/inquiries/${inquiry.id}`, { replace: true });
      },
      onError: (error) => {
        setUncertain(
          !(error instanceof ApiError) ||
            error.status >= 500 ||
            error.status === 429 ||
            error.code === 'REQUEST_IN_PROGRESS',
        );
      },
      onSettled: () => {
        inFlight.current = false;
      },
    });
  };
  const field = (key: keyof ContactFields, value: string) =>
    setFields((old) => ({ ...old, [key]: value }));
  return (
    <div className="iq-detail-grid">
      <section className="event-panel iq-summary">
        <p className="eyebrow">{strategies[bundle.strategy]}</p>
        <h2>{event.title}</h2>
        <p>
          {event.guests_count} гостей · {bundle.supplier_count} поставщиков
        </p>
        <strong className="iq-amount">{money(bundle.total_minor)}</strong>
        <Availability value={bundle.availability} />
        <Lines lines={bundle.lines} />
        <p className="muted">
          Это смета на момент подбора. Сервер повторно проверит условия перед отправкой.
        </p>
      </section>
      <form className="event-panel iq-form" onSubmit={submit}>
        <h2>Контактные данные</h2>
        <p>
          Контакты будут переданы поставщикам в составе заявки. Отправка не создаёт оплату или
          бронирование.
        </p>
        {!valid && (
          <div className="iq-confirm" role="alert">
            Подбор больше не актуален.{' '}
            {uncertain ? (
              'Можно повторить прежний запрос, чтобы проверить результат отправки.'
            ) : (
              <Link to={`/customer/events/${event.id}/recommendations`}>
                Сформируйте новый подбор.
              </Link>
            )}
          </div>
        )}
        {uncertain && (
          <p className="iq-confirm" role="status">
            Ответ сервера не подтверждён. Повторяем только с прежним ключом и данными. Не создавайте
            новую заявку, пока не проверите историю.
          </p>
        )}
        <fieldset disabled={busy || uncertain || !valid}>
          <label className="iq-field">
            Контактное имя
            <input
              required
              minLength={2}
              maxLength={100}
              value={fields.name}
              onChange={(ev) => field('name', ev.target.value)}
            />
          </label>
          <label className="iq-field">
            Электронная почта
            <input
              type="email"
              required
              maxLength={254}
              value={fields.email}
              onChange={(ev) => field('email', ev.target.value)}
            />
          </label>
          <label className="iq-field">
            Телефон (необязательно)
            <input
              type="tel"
              placeholder="+79991234567"
              maxLength={16}
              value={fields.phone}
              onChange={(ev) => field('phone', ev.target.value)}
            />
          </label>
          <label className="iq-field">
            Комментарий (необязательно)
            <textarea
              rows={4}
              maxLength={1000}
              value={fields.message}
              onChange={(ev) => field('message', ev.target.value)}
            />
          </label>
        </fieldset>
        {validation && (
          <p className="field-error" role="alert">
            {validation}
          </p>
        )}
        {mutation.error && <Failure error={mutation.error} />}
        <button type="submit" className="button--primary" disabled={busy || (!valid && !uncertain)}>
          {busy ? 'Отправляем…' : uncertain ? 'Повторить отправку' : 'Отправить заявку'}{' '}
          <Icon name="arrow" />
        </button>
        <ButtonLink to="/customer/inquiries" variant="secondary">
          Мои заявки
        </ButtonLink>
      </form>
    </div>
  );
}
