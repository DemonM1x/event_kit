import { ApiError, errorMessage } from '@/api/errors';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';

export function EventLoading() {
  return (
    <section className="event-panel event-state" role="status">
      <span className="event-icon">
        <Icon name="calendar" />
      </span>
      <p>Загружаем мероприятие…</p>
      <div className="event-loading-line" aria-hidden="true" />
    </section>
  );
}
export function EventError({ error, retry }: { error: unknown; retry?: () => void }) {
  const missing = error instanceof ApiError && error.status === 404;
  return (
    <section className="event-panel event-state" role="alert">
      <span className="event-icon">
        <Icon name="calendar" />
      </span>
      <h2>{missing ? 'Мероприятие не найдено' : 'Не удалось загрузить данные'}</h2>
      <p>
        {missing
          ? 'Возможно, оно не существует или недоступно вашему аккаунту.'
          : errorMessage(error)}
      </p>
      <div className="event-actions">
        {!missing && retry && (
          <button className="button--secondary" type="button" onClick={retry}>
            Повторить
          </button>
        )}
        <ButtonLink variant="secondary" to="/customer/events">
          Мои мероприятия
        </ButtonLink>
      </div>
    </section>
  );
}
