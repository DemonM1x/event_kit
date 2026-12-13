import { DeleteEventPanel } from '@/features/inquiries/DeleteEventPanel';
import { useParams } from 'react-router';
import { useReference } from '@/features/catalog/api/queries';
import { useEvent } from '@/features/events/api/queries';
import { EventError, EventLoading } from '@/features/events/components/EventState';
import { EventSummary } from '@/features/events/components/EventSummary';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';

export function EventDetailPage() {
  const { id = '' } = useParams();
  const query = useEvent(id);
  const reference = useReference();
  if (query.isPending) return <EventLoading />;
  if (query.isError) return <EventError error={query.error} retry={() => void query.refetch()} />;
  const event = query.data;
  return (
    <section className="events-page" aria-labelledby="event-detail-title">
      <ButtonLink to="/customer/events" variant="secondary">
        ← Мои мероприятия
      </ButtonLink>
      <div className="event-header event-heading">
        <div>
          <p className="eyebrow">Сохранённое мероприятие</p>
          <h1 id="event-detail-title">{event.title}</h1>
          <p className="intro">Параметры события сохранены в вашем аккаунте.</p>
        </div>
        <ButtonLink to={`/customer/events/${event.id}/edit`}>
          Редактировать <Icon name="arrow" />
        </ButtonLink>
      </div>
      <div className="event-detail-grid">
        <article className="event-panel">
          <h2>Параметры мероприятия</h2>
          <EventSummary event={event} reference={reference.data} endsAt={event.ends_at} />
        </article>
        <aside className="event-panel event-next">
          <span className="event-icon">
            <Icon name="layers" />
          </span>
          <h2>Следующий шаг</h2>
          <p>Подберите совместимые площадки, оборудование и услуги с учётом параметров события.</p>
          <ButtonLink to={`/customer/events/${event.id}/recommendations`}>
            Подобрать комплект <Icon name="arrow" />
          </ButtonLink>
          <ButtonLink to={`/customer/events/${event.id}/venues`} variant="secondary">
            Выбрать площадку <Icon name="arrow" />
          </ButtonLink>
          <ButtonLink to="/customer/inquiries" variant="secondary">
            Мои заявки
          </ButtonLink>
          <p className="muted">Подбор не создаёт бронирование.</p>
        </aside>
      </div>
      <DeleteEventPanel id={event.id} title={event.title} />
    </section>
  );
}
