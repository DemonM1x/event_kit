import { useParams } from 'react-router';
import { z } from 'zod';
import { OfferDetail } from '@/features/catalog/components/ListingDetail';
import { CatalogEmpty } from '@/features/catalog/components/CatalogStates';
export function OfferDetailPage() {
  const id = z.uuid().safeParse(useParams().id);
  return id.success ? (
    <OfferDetail id={id.data} />
  ) : (
    <div className="catalog-page">
      <CatalogEmpty
        title="Предложение не найдено"
        text="Проверьте ссылку или выберите другое предложение."
        action="В каталог"
        to="/offers"
      />
    </div>
  );
}
