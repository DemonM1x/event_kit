import { useReference } from '@/features/catalog/api/queries';
import { EventError, EventLoading } from '@/features/events/components/EventState';
import { EventWizard } from '@/features/events/components/EventWizard';

export function EventCreatePage() {
  const reference = useReference();
  if (reference.isPending) return <EventLoading />;
  if (!reference.data)
    return <EventError error={reference.error} retry={() => void reference.refetch()} />;
  return <EventWizard reference={reference.data} />;
}
