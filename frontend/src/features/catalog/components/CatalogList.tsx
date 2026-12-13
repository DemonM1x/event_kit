import { Link, useSearchParams } from 'react-router';
import { useOffers, useReference, useVenues } from '../api/queries';
import {
  offerFilters,
  venueFilters,
  pageOffset,
  withPage,
  PAGE_SIZE,
  MAX_OFFSET,
  type CatalogMode,
} from '../utils/filters';
import { CatalogFilters } from './CatalogFilters';
import { CatalogEmpty, CatalogError, CatalogLoading } from './CatalogStates';
import { ListingCard } from './ListingCard';
import { Pagination } from './Pagination';
import { FavoritesStatus } from './FavoritesStatus';
import type { ReactNode } from 'react';

function CatalogTabs({ mode, params }: { mode: CatalogMode; params: URLSearchParams }) {
  const common = new URLSearchParams();
  for (const key of ['city_id', 'q', 'max_price', 'sort']) {
    const value = params.get(key);
    if (value) common.set(key, value);
  }
  const link = (kind?: 'product' | 'service' | 'all') => {
    const query = new URLSearchParams(common);
    if (kind && kind !== 'all') query.set('kind', kind);
    return `${kind ? '/offers' : '/venues'}${query.size ? `?${query}` : ''}`;
  };
  const kind = offerFilters(params).kind;
  const active = mode === 'venues' ? 'venues' : (kind ?? 'all');
  return (
    <nav className="catalog-tabs" aria-label="Разделы каталога">
      <Link
        to={link()}
        className={active === 'venues' ? 'catalog-tab selected' : 'catalog-tab'}
        aria-current={active === 'venues' ? 'page' : false}
      >
        Площадки
      </Link>
      <Link
        to={link('all')}
        className={active === 'all' ? 'catalog-tab selected' : 'catalog-tab'}
        aria-current={active === 'all' ? 'page' : false}
      >
        Все предложения
      </Link>
      <Link
        to={link('product')}
        className={active === 'product' ? 'catalog-tab selected' : 'catalog-tab'}
        aria-current={active === 'product' ? 'page' : false}
      >
        Оборудование
      </Link>
      <Link
        to={link('service')}
        className={active === 'service' ? 'catalog-tab selected' : 'catalog-tab'}
        aria-current={active === 'service' ? 'page' : false}
      >
        Услуги
      </Link>
    </nav>
  );
}

function CatalogFrame({ mode, children }: { mode: CatalogMode; children: ReactNode }) {
  const [params, setParams] = useSearchParams();
  const reference = useReference();
  return (
    <section className="catalog-page" aria-labelledby="catalog-title">
      <p className="eyebrow">Найдите всё необходимое</p>
      <h1 id="catalog-title">Каталог</h1>
      <p className="intro">
        Площадки, оборудование и услуги для вашего события. Сравнивайте предложения и выбирайте
        подходящие условия.
      </p>
      <CatalogTabs mode={mode} params={params} />
      {reference.isPending ? (
        <p role="status" className="catalog-notice">
          Загружаем справочники…
        </p>
      ) : reference.isError ? (
        <CatalogError error={reference.error} retry={() => void reference.refetch()} />
      ) : (
        <CatalogFilters
          key={params.toString()}
          mode={mode}
          params={params}
          reference={reference.data}
          apply={(next) => setParams(next)}
        />
      )}
      {mode === 'venues' && <FavoritesStatus />}
      <p className="catalog-hint">
        Публичный каталог показывает ставки и характеристики. Доступность на конкретную дату
        проверяется при планировании мероприятия.
      </p>
      {children}
    </section>
  );
}

function Results({
  total,
  offset,
  count,
  children,
}: {
  total: number;
  offset: number;
  count: number;
  children: ReactNode;
}) {
  const [params, setParams] = useSearchParams();
  const change = (value: number) => setParams(withPage(params, value));
  return (
    <>
      <div className="catalog-results-head">
        <h2>Предложения</h2>
        <p role="status">
          {count ? `${offset + 1}–${offset + count} из ${total}` : `Найдено: ${total}`}
        </p>
      </div>
      {count === 0 ? (
        <CatalogEmpty
          title={total ? 'На этой странице нет предложений' : 'Ничего не найдено'}
          text={
            total
              ? 'Вернитесь к первой странице результатов.'
              : 'Попробуйте изменить параметры поиска или сбросить фильтры.'
          }
          action={total ? 'К первой странице' : 'Сбросить фильтры'}
          onAction={() => (total ? change(0) : setParams(new URLSearchParams()))}
        />
      ) : (
        <div className="catalog-grid">{children}</div>
      )}
      <Pagination total={total} offset={offset} change={change} />
      {total > Math.floor(MAX_OFFSET / PAGE_SIZE) * PAGE_SIZE + PAGE_SIZE && (
        <p className="catalog-hint">
          Уточните фильтры, чтобы увидеть больше результатов: API ограничивает глубину страниц.
        </p>
      )}
    </>
  );
}

export function VenueCatalog() {
  const [params] = useSearchParams();
  const query = useVenues(venueFilters(params));
  const reference = useReference();
  return (
    <CatalogFrame mode="venues">
      {query.isPending ? (
        <CatalogLoading />
      ) : query.isError ? (
        <CatalogError error={query.error} retry={() => void query.refetch()} />
      ) : (
        <Results
          total={query.data.total}
          offset={query.data.offset}
          count={query.data.items.length}
        >
          {query.data.items.map((item) => (
            <ListingCard
              key={item.id}
              type="venue"
              listing={item}
              cities={reference.data?.cities}
            />
          ))}
        </Results>
      )}
    </CatalogFrame>
  );
}

export function OfferCatalog() {
  const [params] = useSearchParams();
  const query = useOffers(offerFilters(params));
  const reference = useReference();
  return (
    <CatalogFrame mode="offers">
      {query.isPending ? (
        <CatalogLoading />
      ) : query.isError ? (
        <CatalogError error={query.error} retry={() => void query.refetch()} />
      ) : (
        <Results
          total={query.data.total}
          offset={query.data.offset ?? pageOffset(params)}
          count={query.data.items.length}
        >
          {query.data.items.map((item) => (
            <ListingCard
              key={item.id}
              type="offer"
              listing={item}
              cities={reference.data?.cities}
            />
          ))}
        </Results>
      )}
    </CatalogFrame>
  );
}
