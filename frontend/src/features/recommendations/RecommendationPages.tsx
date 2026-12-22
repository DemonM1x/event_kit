import { useState } from 'react';
import { useParams, useSearchParams } from 'react-router';
import { useIsMutating } from '@tanstack/react-query';
import { useAuth } from '@/features/auth/context';
import { useEvent } from '@/features/events/api/queries';
import { canRequest } from '@/features/inquiries/model';
import type { EventRead } from '@/features/events/utils/form';
import { displayDate } from '@/features/events/utils/time';
import { money } from '@/features/catalog/utils/labels';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';
import { useCandidates, useRun, useRuns } from './api/queries';
import { GeneratePanel } from './components/GeneratePanel';
import { BundleDetails, Comparison } from './components/BundleDetails';
import { CandidateCard } from './components/CandidateCard';
import {
  Diagnostics,
  Pagination,
  RecommendationError,
  RecommendationLoading,
} from './components/RecommendationState';
import { PAGE_SIZE, pageOffset, runState, stateLabels } from './utils/model';
import { useCurrentTime } from './utils/useCurrentTime';

function Header({
  event,
  title,
  description,
}: {
  event: EventRead;
  title: string;
  description: string;
}) {
  return (
    <>
      <ButtonLink to={`/customer/events/${event.id}`} variant="secondary">
        ← К мероприятию
      </ButtonLink>
      <header className="rec-header">
        <p className="eyebrow">Конструктор мероприятия</p>
        <h1>{title}</h1>
        <p className="intro">{description}</p>
        <div className="rec-event-meta">
          <span>{event.title}</span>
          <span>{event.guests_count} гостей</span>
          <strong>Текущий бюджет: {money(event.budget_minor)}</strong>
        </div>
      </header>
    </>
  );
}
function usePaging() {
  const [params, setParams] = useSearchParams();
  const offset = pageOffset(params.get('page'));
  const change = (next: number) => setParams(next ? { page: String(next / PAGE_SIZE + 1) } : {});
  return { offset, change };
}
function Candidates({ event }: { event: EventRead }) {
  const { offset, change } = usePaging();
  const query = useCandidates(event.id, event.version, offset);
  const [selected, setSelected] = useState<{ id: string; title: string } | null>(null);
  const { user } = useAuth();
  const busy =
    useIsMutating({ mutationKey: ['recommendations', user?.id, event.id, 'generate'] }) > 0;
  return (
    <section className="rec-page">
      <Header
        event={event}
        title="Подбор площадки"
        description="Подходящие площадки с учётом даты, формата, вместимости и бюджета."
      />
      <div className="rec-toolbar">
        <ButtonLink to={`/customer/events/${event.id}/recommendations`}>
          Автоматический подбор <Icon name="arrow" />
        </ButtonLink>
        <p className="muted">
          Можно доверить выбор площадки системе или выбрать её самостоятельно.
        </p>
      </div>
      {query.isPending ? (
        <RecommendationLoading />
      ) : query.isError ? (
        <RecommendationError
          error={query.error}
          retry={() => void query.refetch()}
          eventId={event.id}
        />
      ) : (
        <>
          <p role="status" className="muted">
            Найдено площадок: {query.data.total}
          </p>
          {!query.data.items.length ? (
            <section className="event-panel event-state">
              <span className="event-icon">
                <Icon name="venue" />
              </span>
              <h2>
                {query.data.total
                  ? 'На этой странице нет площадок'
                  : 'Подходящие площадки не найдены'}
              </h2>
              <p>
                Попробуйте изменить параметры мероприятия или запустить автоматический подбор для
                получения диагностики.
              </p>
              <ButtonLink to={`/customer/events/${event.id}/edit`} variant="secondary">
                Изменить параметры
              </ButtonLink>
            </section>
          ) : (
            <div className="rec-grid">
              {query.data.items.map((candidate) => (
                <CandidateCard
                  key={candidate.venue.id}
                  candidate={candidate}
                  selected={selected?.id === candidate.venue.id}
                  disabled={busy}
                  onSelect={() =>
                    setSelected({ id: candidate.venue.id, title: candidate.venue.title })
                  }
                />
              ))}
            </div>
          )}
          <Pagination offset={offset} total={query.data.total} onChange={change} />
        </>
      )}
      {selected && (
        <GeneratePanel
          key={selected.id}
          event={event}
          venueId={selected.id}
          venueTitle={selected.title}
        />
      )}
    </section>
  );
}
export function VenueCandidatesPage() {
  const { id = '' } = useParams();
  const event = useEvent(id);
  if (event.isPending) return <RecommendationLoading />;
  if (event.isError)
    return (
      <RecommendationError error={event.error} retry={() => void event.refetch()} eventId={id} />
    );
  return <Candidates key={`${event.data.id}:${event.data.version}`} event={event.data} />;
}
function History({ event }: { event: EventRead }) {
  const { offset, change } = usePaging();
  const query = useRuns(event.id, offset);
  const now = useCurrentTime();
  return (
    <section className="rec-page">
      <Header
        event={event}
        title="Подбор комплектов"
        description="Сравните готовые варианты организации события или запустите новый расчёт."
      />
      <GeneratePanel key={`${event.id}:${event.version}`} event={event} venueId={null} />
      <div className="rec-toolbar">
        <ButtonLink to={`/customer/events/${event.id}/venues`} variant="secondary">
          Выбрать площадку самостоятельно <Icon name="arrow" />
        </ButtonLink>
      </div>
      <div className="rec-section-heading">
        <h2>История подборов</h2>
      </div>
      {query.isPending ? (
        <RecommendationLoading />
      ) : query.isError ? (
        <RecommendationError
          error={query.error}
          retry={() => void query.refetch()}
          eventId={event.id}
        />
      ) : (
        <>
          {!query.data.items.length ? (
            <section className="event-panel event-state">
              <span className="event-icon">
                <Icon name="layers" />
              </span>
              <h2>На этой странице пока нет подборов</h2>
              <p>После расчёта результаты будут доступны здесь.</p>
            </section>
          ) : (
            <div className="rec-history">
              {query.data.items.map((run) => (
                <article className="event-panel rec-history-row" key={run.id}>
                  <div>
                    <p className="eyebrow">{displayDate(run.created_at)}</p>
                    <h3>
                      {run.status === 'ok'
                        ? `Комплектов: ${run.bundles.length}`
                        : 'Нет подходящего комплекта'}
                    </h3>
                    <p className="muted">
                      {stateLabels[runState(run, event.version, now)]} · Версия мероприятия:{' '}
                      {run.event_version}
                    </p>
                  </div>
                  <ButtonLink
                    variant="secondary"
                    to={`/customer/events/${event.id}/recommendations/${run.id}`}
                  >
                    Посмотреть результат <Icon name="arrow" />
                  </ButtonLink>
                </article>
              ))}
            </div>
          )}
          <Pagination offset={offset} total={query.data.total} onChange={change} />
        </>
      )}
    </section>
  );
}
export function RecommendationsPage() {
  const { id = '' } = useParams();
  const event = useEvent(id);
  if (event.isPending) return <RecommendationLoading />;
  if (event.isError)
    return (
      <RecommendationError error={event.error} retry={() => void event.refetch()} eventId={id} />
    );
  return <History key={event.data.id} event={event.data} />;
}
export function RecommendationRunPage() {
  const { id = '', runId = '' } = useParams();
  const event = useEvent(id);
  const query = useRun(id, runId);
  const now = useCurrentTime();
  if (event.isPending || query.isPending) return <RecommendationLoading />;
  if (event.isError)
    return (
      <RecommendationError error={event.error} retry={() => void event.refetch()} eventId={id} />
    );
  if (query.isError)
    return (
      <RecommendationError error={query.error} retry={() => void query.refetch()} eventId={id} />
    );
  const run = query.data;
  const status = runState(run, event.data.version, now);
  const minutes = Math.max(0, Math.ceil((Date.parse(run.expires_at) - now) / 60000));
  return (
    <section className="rec-page">
      <Header
        event={event.data}
        title="Результаты подбора"
        description="Сохранённые варианты комплектации, подробная смета и объяснение выбора."
      />
      <div className="event-panel rec-status">
        <div>
          <strong>{stateLabels[status]}</strong>
          <p className="muted">
            Создано: {displayDate(run.created_at)} · Действительно до: {displayDate(run.expires_at)}
            .
          </p>
          {status === 'current' ? (
            <p>Осталось примерно {minutes} мин. Наличие и цены требуют проверки поставщиками.</p>
          ) : (
            <p role="alert">
              Это исторический расчёт. Сформируйте новый подбор перед дальнейшими действиями.
            </p>
          )}
        </div>
        <ButtonLink to={`/customer/events/${id}/recommendations`}>
          Новый подбор <Icon name="arrow" />
        </ButtonLink>
      </div>
      {run.status === 'no_match' || !run.bundles.length ? (
        <section className="event-panel rec-empty">
          <span className="event-icon">
            <Icon name="layers" />
          </span>
          <h2>
            {run.diagnostics.reason_codes.includes('SEARCH_LIMIT')
              ? 'Не удалось найти комплект в пределах поиска'
              : 'Подходящие комплекты не найдены'}
          </h2>
          <Diagnostics run={run} />
          <p>Проверьте параметры мероприятия, бюджет и опубликованные предложения.</p>
          <div className="rec-actions">
            <ButtonLink to={`/customer/events/${id}/edit`} variant="secondary">
              Изменить мероприятие
            </ButtonLink>
            <ButtonLink to={`/customer/events/${id}/venues`} variant="secondary">
              Подбор площадки
            </ButtonLink>
          </div>
        </section>
      ) : (
        <>
          {run.diagnostics.reason_codes.length > 0 && <Diagnostics run={run} />}
          {run.bundles.length > 1 && <Comparison bundles={run.bundles} />}
          <div className="rec-section-heading">
            <h2>Сметы и состав комплектов</h2>
          </div>
          <div className="rec-bundles">
            {run.bundles.map((bundle) => (
              <BundleDetails
                key={bundle.id}
                bundle={bundle}
                inquiryPath={
                  canRequest(run, bundle, event.data.version, event.data.starts_at, now)
                    ? `/customer/events/${id}/recommendations/${runId}/bundles/${bundle.id}/inquiry`
                    : undefined
                }
              />
            ))}
          </div>
        </>
      )}
      <p className="muted rec-footnote">
        Версия алгоритма: {run.algorithm_version}. Версия события в расчёте: {run.event_version}.
        Подбор не создаёт заявку, бронирование или оплату.
      </p>
      <ButtonLink to={`/customer/events/${id}/recommendations`} variant="secondary">
        ← К истории подборов
      </ButtonLink>
    </section>
  );
}
