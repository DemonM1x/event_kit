import { cityNames, formats, money, requirements } from '@/features/catalog/utils/labels';
import type { EventWrite, Reference } from '../utils/form';
import { eventTypes, priorities } from '../utils/form';
import { displayDate } from '../utils/time';

export function EventSummary({
  event,
  reference,
  endsAt,
}: {
  event: EventWrite;
  reference?: Reference;
  endsAt?: string;
}) {
  const city = reference?.cities.find((c) => c.id === event.city_id);
  return (
    <>
      <dl className="event-facts">
        <div>
          <dt>Тип мероприятия</dt>
          <dd>{eventTypes[event.event_type]}</dd>
        </div>
        <div>
          <dt>Формат</dt>
          <dd>{formats[event.format]}</dd>
        </div>
        <div>
          <dt>Город</dt>
          <dd>{cityNames([event.city_id], reference?.cities)}</dd>
        </div>
        <div>
          <dt>Начало</dt>
          <dd>{displayDate(event.starts_at, city?.timezone)}</dd>
        </div>
        {endsAt && (
          <div>
            <dt>Окончание</dt>
            <dd>{displayDate(endsAt, city?.timezone)}</dd>
          </div>
        )}
        <div>
          <dt>Длительность</dt>
          <dd>{event.duration_minutes} мин.</dd>
        </div>
        <div>
          <dt>Количество гостей</dt>
          <dd>{event.guests_count}</dd>
        </div>
        <div>
          <dt>Бюджет</dt>
          <dd>{money(event.budget_minor)}</dd>
        </div>
      </dl>
      <p className="muted">Часовой пояс: {city?.timezone ?? 'UTC'}</p>
      <h3>Дополнительные требования</h3>
      {event.requirements.length ? (
        <ul className="event-requirements-summary">
          {event.requirements.map((r) => (
            <li key={r.code}>
              <span>{requirements[r.code]}</span>
              <span className="tag">{priorities[r.priority]}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">
          Дополнительные требования не указаны. Базовые потребности определит система при подборе.
        </p>
      )}
    </>
  );
}
