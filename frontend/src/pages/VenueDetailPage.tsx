import { useParams } from 'react-router';
import { z } from 'zod';
import { VenueDetail } from '@/features/catalog/components/ListingDetail';
import { CatalogEmpty } from '@/features/catalog/components/CatalogStates';
export function VenueDetailPage() {
  const id = z.uuid().safeParse(useParams().id);
  return id.success ? (
    <VenueDetail id={id.data} />
  ) : (
    <div className="catalog-page">
      <CatalogEmpty
        title="Площадка не найдена"
        text="Проверьте ссылку или выберите другую площадку."
        action="В каталог"
        to="/venues"
      />
    </div>
  );
}
