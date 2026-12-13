import type { ReactNode } from 'react';
import { Link } from 'react-router';
import type { components } from '@/api/generated/schema';
import { Icon } from '@/shared/ui/Icon';
import { useOffer, useReference, useVenue } from '../api/queries';
import {
  categories,
  cityNames,
  formats,
  kinds,
  money,
  priceUnit,
  requirements,
} from '../utils/labels';
import { FavoriteButton } from './FavoriteButton';
import { FavoritesStatus } from './FavoritesStatus';
import { CatalogError, CatalogLoading } from './CatalogStates';

type S = components['schemas'];
function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}
function Included({ items, title }: { items: S['IncludedItem'][]; title: string }) {
  return (
    <section className="catalog-detail-section">
      <h2>{title}</h2>
      {items.length ? (
        <ul className="catalog-included">
          {items.map((item) => (
            <li key={item.code}>
              <Icon name="check" />
              <span>{requirements[item.code]}</span>
              <strong>
                {item.quantity}
                {item.code === 'catering'
                  ? ' чел.'
                  : item.code === 'video_recording'
                    ? ' ч'
                    : ' ед.'}
              </strong>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">Дополнительные позиции не указаны.</p>
      )}
    </section>
  );
}
function DetailFrame({
  title,
  type,
  description,
  company,
  price,
  unit,
  action,
  children,
}: {
  title: string;
  type: 'venue' | 'offer';
  description: string;
  company: S['PublicCompanyRead'];
  price: number;
  unit: S['OfferRead']['price_unit'];
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="catalog-page catalog-detail">
      <Link className="catalog-back" to={type === 'venue' ? '/venues' : '/offers'}>
        ← Назад к каталогу
      </Link>
      <p className="eyebrow">{type === 'venue' ? 'Площадка' : 'Предложение'}</p>
      <div className="catalog-detail-title">
        <h1>{title}</h1>
        {action}
      </div>
      <div className="catalog-detail-grid">
        <div className="catalog-detail-main">
          <section className="catalog-detail-section">
            <div className="catalog-detail-art" aria-hidden="true">
              <Icon name={type === 'venue' ? 'venue' : 'box'} />
              <Icon name="spark" className="catalog-art-star" />
            </div>
            <h2>Описание</h2>
            <p className="catalog-full-description">
              {description || 'Описание пока не добавлено.'}
            </p>
          </section>
          {children}
        </div>
        <aside className="catalog-detail-aside">
          <section className="catalog-detail-section catalog-price-panel">
            <p className="eyebrow">Ставка поставщика</p>
            <strong>{money(price)}</strong>
            <span>{priceUnit(unit)}</span>
            <p>
              Это не итоговая стоимость мероприятия. Доступность и окончательные условия необходимо
              подтвердить.
            </p>
          </section>
          <section className="catalog-detail-section">
            <h2>Поставщик</h2>
            <h3>{company.name}</h3>
            {company.description && (
              <p className="catalog-full-description">{company.description}</p>
            )}
          </section>
        </aside>
      </div>
    </section>
  );
}
export function VenueDetail({ id }: { id: string }) {
  const result = useVenue(id);
  const reference = useReference();
  if (result.isPending)
    return (
      <div className="catalog-page">
        <CatalogLoading detail />
      </div>
    );
  if (result.isError)
    return (
      <div className="catalog-page">
        <CatalogError error={result.error} retry={() => void result.refetch()} back="/venues" />
      </div>
    );
  const v = result.data;
  return (
    <DetailFrame
      title={v.title}
      type="venue"
      description={v.description}
      company={v.company}
      price={v.price_minor}
      unit={v.price_unit}
      action={<FavoriteButton id={v.id} title={v.title} />}
    >
      <FavoritesStatus />
      <section className="catalog-detail-section">
        <h2>Характеристики</h2>
        <dl className="catalog-facts">
          <Fact label="Город">{cityNames([v.city_id], reference.data?.cities)}</Fact>
          <Fact label="Адрес">{v.address}</Fact>
          <Fact label="Вместимость">До {v.capacity} гостей</Fact>
          <Fact label="Резерв мощности">{v.power_watts} Вт</Fact>
          <Fact label="Сторонний кейтеринг">
            {v.external_catering_allowed ? 'Разрешён' : 'Не разрешён'}
          </Fact>
          <Fact label="Подготовка / демонтаж">
            {v.setup_buffer_minutes} / {v.teardown_buffer_minutes} мин.
          </Fact>
        </dl>
        <h3>Форматы мероприятий</h3>
        <div className="catalog-tags">
          {v.formats.map((format) => (
            <span className="tag" key={format}>
              {formats[format]}
            </span>
          ))}
        </div>
      </section>
      <Included items={v.included_items} title="Что включено" />
    </DetailFrame>
  );
}
export function OfferDetail({ id }: { id: string }) {
  const result = useOffer(id);
  const reference = useReference();
  if (result.isPending)
    return (
      <div className="catalog-page">
        <CatalogLoading detail />
      </div>
    );
  if (result.isError)
    return (
      <div className="catalog-page">
        <CatalogError error={result.error} retry={() => void result.refetch()} back="/offers" />
      </div>
    );
  const offer = result.data;
  return (
    <DetailFrame
      title={offer.title}
      type="offer"
      description={offer.description}
      company={offer.company}
      price={offer.price_minor}
      unit={offer.price_unit}
    >
      <section className="catalog-detail-section">
        <h2>Характеристики</h2>
        <dl className="catalog-facts">
          <Fact label="Города">{cityNames(offer.city_ids, reference.data?.cities)}</Fact>
          <Fact label="Категория">{categories[offer.category]}</Fact>
          <Fact label="Тип">{kinds[offer.kind]}</Fact>
          <Fact
            label={
              offer.price_unit === 'person' ? 'Максимум гостей' : 'Количество единиц исполнения'
            }
          >
            {offer.quantity_available}
          </Fact>
          <Fact label="Потребляемая мощность">{offer.power_watts} Вт</Fact>
          <Fact label="Доставка">{money(offer.delivery_minor)}</Fact>
          <Fact label="Монтаж / демонтаж">
            {offer.setup_minutes} / {offer.teardown_minutes} мин.
          </Fact>
        </dl>
      </section>
      <Included items={offer.provides} title="Что предоставляет одна единица исполнения" />
    </DetailFrame>
  );
}
