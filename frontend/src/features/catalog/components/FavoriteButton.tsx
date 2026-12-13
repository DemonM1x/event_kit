import { Link, useLocation } from 'react-router';
import { useIsMutating } from '@tanstack/react-query';
import { useAuth } from '@/features/auth/context';
import { errorMessage } from '@/api/errors';
import { useFavoriteMutation, useFavorites } from '../api/queries';

function Heart({ active = false }: { active?: boolean }) {
  return (
    <svg
      className="ui-icon"
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill={active ? 'currentColor' : 'none'}
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8l1.1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8Z" />
    </svg>
  );
}

export function FavoriteButton({ id, title }: { id: string; title: string }) {
  const auth = useAuth();
  const location = useLocation();
  const favorites = useFavorites();
  const mutation = useFavoriteMutation(id);
  const pending = useIsMutating({ mutationKey: ['favorite-mutation', auth.user?.id, id] }) > 0;
  if (auth.user?.role === 'seller' || auth.status === 'loading') return null;
  if (!auth.user)
    return (
      <Link
        className="favorite-button"
        to="/login"
        state={{ from: location.pathname }}
        aria-label={`Войти, чтобы добавить в избранное: ${title}`}
        title="Войдите, чтобы сохранять площадки"
      >
        <Heart />
      </Link>
    );
  const active = favorites.data?.some((item) => item.id === id) ?? false;
  const label = `${active ? 'Убрать из избранного' : 'Добавить в избранное'}: ${title}`;
  return (
    <div className="favorite-control">
      <button
        className={`favorite-button${active ? ' is-favorite' : ''}`}
        type="button"
        title={label}
        aria-label={label}
        aria-pressed={active}
        disabled={favorites.isPending || favorites.isError || pending}
        onClick={() => mutation.mutate(!active)}
      >
        <Heart active={active} />
      </button>
      {mutation.isError && (
        <p className="field-error favorite-error" role="alert">
          {errorMessage(mutation.error)}
        </p>
      )}
    </div>
  );
}
