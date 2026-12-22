import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, unwrap } from '@/api/errors';
import { useApi, useAuth, useSession } from '@/features/auth/context';
import type { EventRead, EventWrite } from '../utils/form';

export const EVENT_PAGE_SIZE = 12;
export const EVENT_MAX_OFFSET = 10000;
export function useEvents(offset: number) {
  const api = useApi();
  const { user } = useAuth();
  return useQuery({
    queryKey: ['events', user?.id, 'list', offset],
    enabled: user?.role === 'customer',
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/events', {
          params: { query: { limit: EVENT_PAGE_SIZE, offset } },
          signal,
        }),
      ),
  });
}
export function useEvent(id: string) {
  const api = useApi();
  const { user } = useAuth();
  return useQuery({
    queryKey: ['events', user?.id, 'detail', id],
    enabled: user?.role === 'customer' && !!id,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/events/{event_id}', { params: { path: { event_id: id } }, signal }),
      ),
  });
}
export function useSaveEvent(original?: EventRead) {
  const session = useSession();
  const { user } = useAuth();
  const cache = useQueryClient();
  const userId = user?.id;
  return useMutation({
    mutationFn: async (body: EventWrite) => {
      const current = session.getSnapshot().user;
      if (!userId || current?.id !== userId || current.role !== 'customer')
        throw new Error('Сессия изменена.');
      const saved = original
        ? unwrap(
            await session.api.PATCH('/api/v1/events/{event_id}', {
              params: {
                path: { event_id: original.id },
                header: { 'If-Match': `"${original.version}"` },
              },
              body,
            }),
          )
        : unwrap(await session.api.POST('/api/v1/events', { body }));
      if (session.getSnapshot().user?.id !== userId)
        throw new DOMException('Session changed', 'AbortError');
      return saved;
    },
    onSuccess: async (saved) => {
      if (session.getSnapshot().user?.id !== userId) return;
      cache.setQueryData(['events', userId, 'detail', saved.id], saved);
      await Promise.all([
        cache.invalidateQueries({ queryKey: ['events', userId, 'list'] }),
        cache.invalidateQueries({ queryKey: ['recommendations', userId, saved.id] }),
      ]);
    },
  });
}

export function useDeleteEvent(id: string) {
  const session = useSession();
  const { user } = useAuth();
  const cache = useQueryClient();
  const userId = user?.id;
  return useMutation({
    retry: false,
    mutationFn: async () => {
      const current = session.getSnapshot().user;
      if (!userId || current?.id !== userId || current.role !== 'customer')
        throw new Error('Сессия изменена.');
      const { response, error } = await session.api.DELETE('/api/v1/events/{event_id}', {
        params: { path: { event_id: id } },
      });
      if (response.status !== 204) throw new ApiError(response.status, error, response.headers);
      if (session.getSnapshot().user?.id !== userId)
        throw new DOMException('Session changed', 'AbortError');
    },
    onSuccess: () => {
      if (session.getSnapshot().user?.id !== userId) return;
      void cache.invalidateQueries({ queryKey: ['events', userId, 'list'] });
    },
  });
}
