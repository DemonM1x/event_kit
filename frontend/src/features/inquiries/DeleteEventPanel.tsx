import { useState } from 'react';
import { useNavigate } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';
import { ApiError, errorMessage } from '@/api/errors';
import { useAuth } from '@/features/auth/context';
import { useDeleteEvent } from '@/features/events/api/queries';
import { ButtonLink } from '@/shared/ui/ButtonLink';

export function DeleteEventPanel({ id, title }: { id: string; title: string }) {
  const [confirm, setConfirm] = useState(false);
  const mutation = useDeleteEvent(id);
  const navigate = useNavigate();
  const cache = useQueryClient();
  const { user } = useAuth();
  const remove = () => {
    if (!confirm || mutation.isPending || mutation.isSuccess) return;
    mutation.mutate(undefined, {
      onSuccess: () => {
        void navigate('/customer/events', { replace: true });
        cache.removeQueries({ queryKey: ['events', user?.id, 'detail', id], type: 'inactive' });
      },
    });
  };
  return (
    <section className="event-panel iq-danger-zone">
      <h2>Удаление мероприятия</h2>
      <p>
        Удалить мероприятие можно, если у него нет ожидающих или принятых позиций заявок. История
        заявок остаётся на сервере.
      </p>
      {confirm ? (
        <div className="iq-confirm">
          <p>Удалить «{title}»? Восстановление через интерфейс недоступно.</p>
          <div className="event-actions">
            <button
              type="button"
              className="button--secondary iq-danger"
              disabled={mutation.isPending || mutation.isSuccess}
              onClick={remove}
            >
              {mutation.isPending ? 'Удаляем…' : 'Подтвердить удаление'}
            </button>
            <button
              type="button"
              className="button--secondary"
              disabled={mutation.isPending}
              onClick={() => {
                setConfirm(false);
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
          onClick={() => setConfirm(true)}
        >
          Удалить мероприятие
        </button>
      )}
      {mutation.error && (
        <div role="alert" className="iq-confirm">
          <p>
            {mutation.error instanceof ApiError && mutation.error.status === 409
              ? 'Мероприятие нельзя удалить: есть активные позиции заявок.'
              : errorMessage(mutation.error)}
          </p>
          <ButtonLink to="/customer/inquiries" variant="secondary">
            Проверить заявки
          </ButtonLink>
        </div>
      )}
    </section>
  );
}
