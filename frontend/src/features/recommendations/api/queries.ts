import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, unwrap } from '@/api/errors';
import { useApi, useAuth, useSession } from '@/features/auth/context';
import { PAGE_SIZE, type Attempt, type GenerateRequest } from '../utils/model';

// Event version is part of candidate keys; historical run IDs remain immutable.
export function useCandidates(id: string, version: number, offset: number) {
  const api = useApi();
  const { user } = useAuth();
  return useQuery({
    queryKey: ['recommendations', user?.id, id, 'candidates', version, offset],
    enabled: user?.role === 'customer' && !!id && version > 0,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/events/{event_id}/venue-candidates', {
          params: { path: { event_id: id }, query: { limit: PAGE_SIZE, offset } },
          signal,
        }),
      ),
  });
}
export function useRuns(id: string, offset: number) {
  const api = useApi();
  const { user } = useAuth();
  return useQuery({
    queryKey: ['recommendations', user?.id, id, 'history', offset],
    enabled: user?.role === 'customer' && !!id,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/events/{event_id}/recommendation-runs', {
          params: { path: { event_id: id }, query: { limit: PAGE_SIZE, offset } },
          signal,
        }),
      ),
  });
}
export function useRun(id: string, runId: string) {
  const api = useApi();
  const { user } = useAuth();
  return useQuery({
    queryKey: ['recommendations', user?.id, id, 'run', runId],
    enabled: user?.role === 'customer' && !!id && !!runId,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/events/{event_id}/recommendation-runs/{run_id}', {
          params: { path: { event_id: id, run_id: runId } },
          signal,
        }),
      ),
  });
}
export function useGenerate(id: string) {
  const session = useSession();
  const { user } = useAuth();
  const cache = useQueryClient();
  const userId = user?.id;
  return useMutation({
    mutationKey: ['recommendations', userId, id, 'generate'],
    retry: false,
    mutationFn: async (attempt: Attempt) => {
      const current = session.getSnapshot().user;
      if (!userId || current?.id !== userId || current.role !== 'customer')
        throw new Error('Сессия изменена.');
      const body: GenerateRequest = { venue_id: attempt.venueId, max_bundles: 3 };
      const run = unwrap(
        await session.api.POST('/api/v1/events/{event_id}/recommendation-runs', {
          params: { path: { event_id: id }, header: { 'Idempotency-Key': attempt.key } },
          body,
        }),
      );
      if (session.getSnapshot().user?.id !== userId)
        throw new DOMException('Session changed', 'AbortError');
      return run;
    },
    onError: (error) => {
      if (session.getSnapshot().user?.id !== userId) return;
      if (
        error instanceof ApiError &&
        ['VERSION_CONFLICT', 'STALE_RECOMMENDATION'].includes(error.code)
      ) {
        void cache.invalidateQueries({ queryKey: ['events', userId, 'detail', id] });
        void cache.invalidateQueries({ queryKey: ['recommendations', userId, id, 'candidates'] });
      }
    },
    onSuccess: (run) => {
      if (session.getSnapshot().user?.id !== userId) return;
      cache.setQueryData(['recommendations', userId, id, 'run', run.id], run);
      void cache.invalidateQueries({ queryKey: ['recommendations', userId, id, 'history'] });
      void cache.invalidateQueries({ queryKey: ['events', userId, 'detail', id] });
    },
  });
}
