import { ApiError, errorMessage } from '@/api/errors';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';
import {
  MAX_OFFSET,
  PAGE_SIZE,
  availabilityLabels,
  diagnosticLabel,
  type Bundle,
  type Run,
} from '../utils/model';

export function RecommendationLoading() {
  return (
    <section className="event-panel event-state" role="status">
      <span className="event-icon">
        <Icon name="layers" />
      </span>
      <p>Загружаем данные подбора…</p>
      <div className="event-loading-line" aria-hidden="true" />
    </section>
  );
}
export function RecommendationError({
  error,
  retry,
  eventId,
}: {
  error: unknown;
  retry: () => void;
  eventId: string;
}) {
  return (
    <section className="event-panel event-state" role="alert">
      <h2>Не удалось загрузить подбор</h2>
      <p>
        {error instanceof ApiError && error.status === 404
          ? 'Ресурс не найден или недоступен вашему аккаунту.'
          : errorMessage(error)}
      </p>
      <div className="event-actions">
        <button type="button" className="button--secondary" onClick={retry}>
          Повторить
        </button>
        <ButtonLink to={`/customer/events/${eventId}`} variant="secondary">
          К мероприятию
        </ButtonLink>
      </div>
    </section>
  );
}
export function Availability({ value }: { value: Bundle['availability'] }) {
  return (
    <span className={`rec-availability rec-availability--${value}`}>
      {availabilityLabels[value]}
    </span>
  );
}
export function Diagnostics({ run }: { run: Run }) {
  return (
    <div className="rec-note">
      <p>
        Подходящих площадок по предварительной проверке:{' '}
        <strong>{run.diagnostics.eligible_venues}</strong>
      </p>
      {run.diagnostics.reason_codes.length > 0 && (
        <ul>
          {run.diagnostics.reason_codes.map((code) => (
            <li key={code}>{diagnosticLabel(code)}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
export function Pagination({
  offset,
  total,
  onChange,
}: {
  offset: number;
  total: number;
  onChange: (offset: number) => void;
}) {
  if (total <= PAGE_SIZE && offset === 0) return null;
  return (
    <nav className="event-pagination" aria-label="Страницы результатов">
      <button
        type="button"
        className="button--secondary"
        disabled={offset === 0}
        onClick={() => onChange(offset - PAGE_SIZE)}
      >
        ← Назад
      </button>
      <span>Страница {offset / PAGE_SIZE + 1}</span>
      <button
        type="button"
        className="button--secondary"
        disabled={offset + PAGE_SIZE >= total || offset + PAGE_SIZE > MAX_OFFSET}
        onClick={() => onChange(offset + PAGE_SIZE)}
      >
        Далее →
      </button>
    </nav>
  );
}
