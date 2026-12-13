import { Link, useSearchParams } from 'react-router';
import { useReference } from '@/features/catalog/api/queries';
import { cityNames, money } from '@/features/catalog/utils/labels';
import { EVENT_MAX_OFFSET, EVENT_PAGE_SIZE, useEvents } from '@/features/events/api/queries';
import { EventError, EventLoading } from '@/features/events/components/EventState';
import { eventTypes } from '@/features/events/utils/form';
import { displayDate } from '@/features/events/utils/time';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';

export function EventsPage() {
  const [params, setParams] = useSearchParams();
  const rawPage = Number(params.get('page') ?? '1');
  const page =
    Number.isSafeInteger(rawPage) && rawPage >= 1
      ? Math.min(rawPage, Math.floor(EVENT_MAX_OFFSET / EVENT_PAGE_SIZE) + 1)
      : 1;
  const offset = (page - 1) * EVENT_PAGE_SIZE;
  const query = useEvents(offset);
  const reference = useReference();
  const changePage = (next: number) => setParams(next === 1 ? {} : { page: String(next) });
  return (
    <section className="events-page" aria-labelledby="events-title">
      <div className="event-header">
        <div>
          <p className="eyebrow">Ваше пространство</p>
          <h1 id="events-title">Мои мероприятия</h1>
          <p className="intro">Планируйте события и возвращайтесь к сохранённым параметрам.</p>
        </div>
        <ButtonLink to="/customer/events/new">
          Создать мероприятие <Icon name="arrow" />
        </ButtonLink>
      </div>
      {query.isPending ? (
        <EventLoading />
      ) : query.isError ? (
        <EventError error={query.error} retry={() => void query.refetch()} />
      ) : (
        <>
          <p className="muted" role="status">
            Всего мероприятий: {query.data.total}
          </p>
          {query.data.items.length === 0 ? (
            <div className="event-panel event-state">
              <span className="event-icon">
                <Icon name="calendar" />
              </span>
              <h2>
                {query.data.total ? 'На этой странице нет мероприятий' : 'Пока нет мероприятий'}
              </h2>
              <p>
                {query.data.total
                  ? 'Вернитесь к первой странице.'
                  : 'Создайте первое событие, чтобы сохранить его параметры.'}
              </p>
              {query.data.total ? (
                <button className="button--secondary" type="button" onClick={() => changePage(1)}>
                  К первой странице
                </button>
              ) : (
                <ButtonLink to="/customer/events/new">
                  Начать планирование <Icon name="arrow" />
                </ButtonLink>
              )}
            </div>
          ) : (
            <div className="event-grid">
              {query.data.items.map((event) => {
                const city = reference.data?.cities.find((c) => c.id === event.city_id);
                return (
                  <article className="event-panel event-card" key={event.id}>
                    <div className="event-card-top">
                      <span className="event-icon">
                        <Icon name="calendar" />
                      </span>
                      <span className="tag">{eventTypes[event.event_type]}</span>
                    </div>
                    <h2>
                      <Link to={`/customer/events/${event.id}`}>{event.title}</Link>
                    </h2>
                    <p className="muted">
                      {cityNames([event.city_id], reference.data?.cities)} · {event.guests_count}{' '}
                      гостей
                    </p>
                    <p className="muted">{displayDate(event.starts_at, city?.timezone)}</p>
                    <div className="event-card-bottom">
                      <div>
                        <span className="muted">Бюджет</span>
                        <strong>{money(event.budget_minor)}</strong>
                      </div>
                      <ButtonLink
                        variant="secondary"
                        to={`/customer/events/${event.id}`}
                        aria-label={`Подробнее: ${event.title}`}
                      >
                        Подробнее <Icon name="arrow" />
                      </ButtonLink>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
          {(query.data.total > EVENT_PAGE_SIZE || page > 1) && (
            <nav className="event-pagination" aria-label="Страницы мероприятий">
              <button
                className="button--secondary"
                type="button"
                disabled={page === 1}
                onClick={() => changePage(page - 1)}
              >
                ← Назад
              </button>
              <span>Страница {page}</span>
              <button
                className="button--secondary"
                type="button"
                disabled={
                  offset + EVENT_PAGE_SIZE >= query.data.total ||
                  offset + EVENT_PAGE_SIZE > EVENT_MAX_OFFSET
                }
                onClick={() => changePage(page + 1)}
              >
                Далее →
              </button>
            </nav>
          )}
        </>
      )}
    </section>
  );
}
