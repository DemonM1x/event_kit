import { useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import { useIsMutating } from '@tanstack/react-query';
import { useAuth } from '@/features/auth/context';
import { ApiError, errorMessage } from '@/api/errors';
import { useGenerate } from '../api/queries';
import { generationAttempt, type Attempt } from '../utils/model';
import type { EventRead } from '@/features/events/utils/form';
import { Icon } from '@/shared/ui/Icon';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { useCurrentTime } from '../utils/useCurrentTime';

export function GeneratePanel({
  event,
  venueId,
  venueTitle,
}: {
  event: EventRead;
  venueId: string | null;
  venueTitle?: string;
}) {
  const mutation = useGenerate(event.id);
  const { user } = useAuth();
  const generating =
    useIsMutating({ mutationKey: ['recommendations', user?.id, event.id, 'generate'] }) > 0;
  const navigate = useNavigate();
  const attempt = useRef<Attempt | null>(null);
  const inFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const now = useCurrentTime();
  const past = Date.parse(event.starts_at) <= now;
  const generate = () => {
    if (past || generating || inFlight.current) return;
    const next = generationAttempt(attempt.current, venueId, event.version, () =>
      crypto.randomUUID(),
    );
    attempt.current = next;
    inFlight.current = true;
    setBusy(true);
    mutation.mutate(next, {
      onSuccess: (run) => {
        attempt.current = null;
        void navigate(`/customer/events/${event.id}/recommendations/${run.id}`);
      },
      onSettled: () => {
        inFlight.current = false;
        setBusy(false);
      },
    });
  };
  const error = mutation.error;
  const message =
    error instanceof ApiError && error.code === 'REQUEST_IN_PROGRESS'
      ? 'Подбор ещё выполняется. Повторите запрос немного позже.'
      : error instanceof ApiError &&
          ['STALE_RECOMMENDATION', 'VERSION_CONFLICT'].includes(error.code)
        ? 'Данные изменились во время подбора. Проверьте мероприятие и запустите подбор снова.'
        : errorMessage(error);
  return (
    <section className="event-panel rec-generate" aria-label="Запуск подбора">
      <div>
        <p className="eyebrow">Автоматическое комплектование</p>
        <h2>{venueTitle ? `Подбор для площадки: ${venueTitle}` : 'Подобрать лучший комплект'}</h2>
        <p className="muted">
          {venueId
            ? 'Система подберёт оборудование и услуги для выбранной площадки.'
            : 'Система рассмотрит все подходящие площадки и предложит до трёх различных вариантов.'}
        </p>
      </div>
      {past && (
        <p role="alert" className="rec-note">
          Дата начала уже прошла. Измените мероприятие перед новым подбором.
        </p>
      )}
      {error && (
        <div role="alert" className="rec-note">
          <p>{message}</p>
          {error instanceof ApiError && error.requestId && (
            <p className="muted">Код запроса: {error.requestId}</p>
          )}
        </div>
      )}
      <div className="rec-actions">
        <button
          className="button--primary"
          type="button"
          disabled={past || busy || generating || mutation.isPending}
          onClick={generate}
        >
          {busy || generating || mutation.isPending
            ? 'Подбираем комплект…'
            : error
              ? 'Повторить подбор'
              : 'Подобрать комплект'}
          <Icon name="arrow" />
        </button>
        {past && (
          <ButtonLink to={`/customer/events/${event.id}/edit`} variant="secondary">
            Изменить дату
          </ButtonLink>
        )}
      </div>
      {(busy || generating || mutation.isPending) && (
        <div role="status">
          <p className="muted">
            Проверяем совместимость, доступность и бюджет. Не закрывайте страницу.
          </p>
          <div className="event-loading-line" aria-hidden="true" />
        </div>
      )}
      <p className="muted rec-footnote">
        Результаты подбора не являются бронированием. Условия и наличие подтверждают поставщики.
      </p>
    </section>
  );
}
