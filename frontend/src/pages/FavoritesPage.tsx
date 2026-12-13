import { useSearchParams } from 'react-router';
import { useFavorites, useReference } from '@/features/catalog/api/queries';
import {
  CatalogEmpty,
  CatalogError,
  CatalogLoading,
} from '@/features/catalog/components/CatalogStates';
import { ListingCard } from '@/features/catalog/components/ListingCard';
import { Pagination } from '@/features/catalog/components/Pagination';
import { PAGE_SIZE, pageOffset, withPage } from '@/features/catalog/utils/filters';
import { ButtonLink } from '@/shared/ui/ButtonLink';

export function FavoritesPage() {
  const query = useFavorites();
  const reference = useReference();
  const [params, setParams] = useSearchParams();
  const offset = pageOffset(params);
  const total = query.data?.length ?? 0;
  const effective = Math.min(offset, Math.max(0, Math.ceil(total / PAGE_SIZE) - 1) * PAGE_SIZE);
  return (
    <section className="catalog-page" aria-labelledby="favorites-title">
      <p className="eyebrow">Ваше пространство</p>
      <div className="catalog-detail-title">
        <h1 id="favorites-title">Избранное</h1>
        <ButtonLink to="/venues" variant="secondary">
          К площадкам
        </ButtonLink>
      </div>
      <p className="intro">
        Сохранённые площадки, к которым можно вернуться позже. Оборудование и услуги пока не
        поддерживают избранное.
      </p>
      {query.isPending ? (
        <CatalogLoading />
      ) : query.isError ? (
        <CatalogError error={query.error} retry={() => void query.refetch()} />
      ) : total === 0 ? (
        <CatalogEmpty
          title="Пока нет сохранённых площадок"
          text="Нажмите на сердечко в каталоге, чтобы добавить площадку сюда."
          action="Найти площадку"
          to="/venues"
        />
      ) : (
        <>
          <p className="catalog-hint" role="status">
            Сохранено: {total}
          </p>
          <div className="catalog-grid">
            {query.data.slice(effective, effective + PAGE_SIZE).map((item) => (
              <ListingCard
                key={item.id}
                type="venue"
                listing={item}
                cities={reference.data?.cities}
              />
            ))}
          </div>
          <Pagination
            total={total}
            offset={effective}
            change={(next) => setParams(withPage(params, next))}
          />
        </>
      )}
    </section>
  );
}
