import { ApiError, errorMessage } from '@/api/errors';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';

export function CatalogLoading({ detail = false }: { detail?: boolean }) {
  return (
    <div role="status" aria-live="polite">
      <p className="muted">Загружаем каталог…</p>
      <div className={detail ? 'catalog-detail-grid' : 'catalog-grid'} aria-hidden="true">
        {(detail ? [1, 2] : [1, 2, 3]).map((i) => (
          <div className="catalog-skeleton" key={i}>
            <div />
            <span />
            <span />
          </div>
        ))}
      </div>
    </div>
  );
}
export function CatalogError({
  error,
  retry,
  back,
}: {
  error: unknown;
  retry: () => void;
  back?: string;
}) {
  const missing = error instanceof ApiError && error.status === 404;
  return (
    <section className="catalog-state" role="alert">
      <span className="catalog-icon">
        <Icon name="box" />
      </span>
      <h2>{missing ? 'Предложение не найдено' : 'Не удалось загрузить данные'}</h2>
      <p>{missing ? 'Возможно, поставщик снял его с публикации.' : errorMessage(error)}</p>
      <div className="catalog-actions">
        {!missing && (
          <button type="button" className="button--secondary" onClick={retry}>
            Повторить
          </button>
        )}
        {back && (
          <ButtonLink to={back} variant="secondary">
            Вернуться в каталог
          </ButtonLink>
        )}
      </div>
    </section>
  );
}
export function CatalogEmpty({
  title,
  text,
  action,
  onAction,
  to,
}: {
  title: string;
  text: string;
  action?: string;
  onAction?: () => void;
  to?: string;
}) {
  return (
    <section className="catalog-state">
      <span className="catalog-icon">
        <Icon name="layers" />
      </span>
      <h2>{title}</h2>
      <p>{text}</p>
      {action &&
        (to ? (
          <ButtonLink to={to}>
            {action}
            <Icon name="arrow" />
          </ButtonLink>
        ) : (
          <button type="button" className="button--secondary" onClick={onAction}>
            {action}
          </button>
        ))}
    </section>
  );
}
