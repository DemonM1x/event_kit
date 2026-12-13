import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, unwrap } from '@/api/errors';
import type { components } from '@/api/generated/schema';
import { useApi, useAuth, useSession } from '@/features/auth/context';
import type { OfferFilters, VenueFilters } from '../utils/filters';
import { MAX_OFFSET } from '../utils/filters';

export function useReference() {
  const api = useApi();
  return useQuery({
    queryKey: ['reference'],
    staleTime: 5 * 60 * 1000,
    queryFn: async ({ signal }) => unwrap(await api.GET('/api/v1/reference', { signal })),
  });
}
export function useVenues(query: VenueFilters) {
  const api = useApi();
  return useQuery({
    queryKey: ['catalog', 'venues', query],
    staleTime: 30_000,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET('/api/v1/venues', { params: { query }, signal })),
  });
}
export function useOffers(query: OfferFilters) {
  const api = useApi();
  return useQuery({
    queryKey: ['catalog', 'offers', query],
    staleTime: 30_000,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET('/api/v1/offers', { params: { query }, signal })),
  });
}
export function useVenue(id: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['catalog', 'venue', id],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/venues/{venue_id}', { params: { path: { venue_id: id } }, signal }),
      ),
  });
}
export function useOffer(id: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['catalog', 'offer', id],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/offers/{offer_id}', { params: { path: { offer_id: id } }, signal }),
      ),
  });
}

// The API has no membership endpoint. Read all favorite pages once per customer,
// share the cache between buttons and the favorites screen; never guess membership.
export function useFavorites() {
  const api = useApi();
  const { user } = useAuth();
  const customerId = user?.role === 'customer' ? user.id : null;
  return useQuery({
    queryKey: ['favorites', customerId],
    enabled: customerId !== null,
    staleTime: 30_000,
    queryFn: async ({ signal }) => {
      const items = new Map<string, components['schemas']['VenueRead']>();
      const limit = 100;
      for (let offset = 0; offset <= MAX_OFFSET; offset += limit) {
        const page = unwrap(
          await api.GET('/api/v1/favorites/venues', {
            params: { query: { limit, offset, sort: 'newest' } },
            signal,
          }),
        );
        for (const venue of page.items) items.set(venue.id, venue);
        if (offset + page.items.length >= page.total || page.items.length === 0)
          return [...items.values()];
      }
      throw new Error('Список избранного превышает ограничение API.');
    },
  });
}

export function useFavoriteMutation(id: string) {
  const session = useSession();
  const { user } = useAuth();
  const cache = useQueryClient();
  const customerId = user?.role === 'customer' ? user.id : null;
  return useMutation({
    mutationKey: ['favorite-mutation', customerId, id],
    mutationFn: async (add: boolean) => {
      const current = session.getSnapshot().user;
      if (!customerId || current?.id !== customerId || current.role !== 'customer')
        throw new Error('Требуется аккаунт заказчика.');
      const params = { path: { venue_id: id } };
      const result = add
        ? await session.api.PUT('/api/v1/favorites/venues/{venue_id}', { params })
        : await session.api.DELETE('/api/v1/favorites/venues/{venue_id}', { params });
      // 204 has no JSON body; unwrap is for JSON responses only.
      if (!result.response.ok)
        throw new ApiError(result.response.status, result.error, result.response.headers);
    },
    onSettled: async () => {
      if (session.getSnapshot().user?.id === customerId)
        await cache.invalidateQueries({ queryKey: ['favorites', customerId] });
    },
  });
}
