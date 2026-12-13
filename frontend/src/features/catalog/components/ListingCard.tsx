import { Link } from 'react-router';
import type { components } from '@/api/generated/schema';
import { Icon } from '@/shared/ui/Icon';
import { FavoriteButton } from './FavoriteButton';
import { categories, cityNames, kinds, money, priceUnit } from '../utils/labels';

type S = components['schemas'];
type Props = { cities?: S['CityRead'][] } & (
  | { type: 'venue'; listing: S['VenueRead'] }
  | { type: 'offer'; listing: S['OfferRead'] }
);
export function ListingCard(props: Props) {
  const item = props.listing;
  const venue = props.type === 'venue' ? props.listing : null;
  const offer = props.type === 'offer' ? props.listing : null;
  const href = `/${props.type === 'venue' ? 'venues' : 'offers'}/${encodeURIComponent(item.id)}`;
  return (
    <article className="catalog-card">
      <div className="catalog-card-art" aria-hidden="true">
        <span className="catalog-art-orbit" />
        <Icon name={venue ? 'venue' : offer?.kind === 'service' ? 'layers' : 'box'} />
        <Icon name="spark" className="catalog-art-star" />
      </div>
      <div className="catalog-card-body">
        <div className="catalog-card-top">
          <span className="tag">
            {venue ? 'Площадка' : offer ? categories[offer.category] : ''}
          </span>
          {venue && <FavoriteButton id={venue.id} title={venue.title} />}
        </div>
        <h2>
          <Link to={href}>{item.title}</Link>
        </h2>
        <p className="catalog-meta">
          {cityNames(venue ? [venue.city_id] : (offer?.city_ids ?? []), props.cities)}
          {venue ? ` · До ${venue.capacity} гостей` : offer ? ` · ${kinds[offer.kind]}` : ''}
        </p>
        <p className="catalog-description">{item.description || 'Описание пока не добавлено.'}</p>
        <div className="catalog-card-bottom">
          <div>
            <strong>{money(item.price_minor)}</strong>
            <small>{priceUnit(item.price_unit)}</small>
          </div>
          <Link
            to={href}
            className="button button--secondary"
            aria-label={`Подробнее: ${item.title}`}
          >
            Подробнее <Icon name="arrow" />
          </Link>
        </div>
      </div>
    </article>
  );
}
