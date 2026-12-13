import { useAuth } from '@/features/auth/context';
import { errorMessage } from '@/api/errors';
import { useFavorites } from '../api/queries';

export function FavoritesStatus() {
  const { user } = useAuth();
  const favorites = useFavorites();
  if (user?.role !== 'customer' || !favorites.isError) return null;
  return (
    <div className="catalog-notice" role="alert">
      <p>Не удалось загрузить избранное. {errorMessage(favorites.error)}</p>
      <button className="button--secondary" type="button" onClick={() => void favorites.refetch()}>
        Повторить загрузку избранного
      </button>
    </div>
  );
}
