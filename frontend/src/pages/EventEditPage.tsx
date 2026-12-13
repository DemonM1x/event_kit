import { useState } from 'react';
import { useParams } from 'react-router';
import { useReference } from '@/features/catalog/api/queries';
import { useEvent } from '@/features/events/api/queries';
import { EventError, EventLoading } from '@/features/events/components/EventState';
import { EventWizard } from '@/features/events/components/EventWizard';

export function EventEditPage() {
  const { id = '' } = useParams();
  const query = useEvent(id);
  const reference = useReference();
  const [revision, setRevision] = useState(0);
  if (query.isPending || reference.isPending) return <EventLoading />;
  if (!query.data) return <EventError error={query.error} retry={() => void query.refetch()} />;
  if (!reference.data)
    return <EventError error={reference.error} retry={() => void reference.refetch()} />;
  async function reload() {
    await query.refetch({ throwOnError: true });
    setRevision((value) => value + 1);
  }
  return (
    <EventWizard
      key={`${id}:${revision}`}
      event={query.data}
      reference={reference.data}
      reload={reload}
    />
  );
}
