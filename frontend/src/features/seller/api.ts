import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { ApiError, unwrap } from '@/api/errors';
import { useAuth, useSession } from '@/features/auth/context';
import type { components } from '@/api/generated/schema';
import type { Company, Kind, Venue, Offer, Status, Interval } from './model';
type S = components['schemas'];
const header = (version: number) => ({ 'If-Match': `"${version}"` });
export const PAGE_SIZE = 12;
export function useCompany() {
  const session = useSession();
  const { user } = useAuth();
  return useQuery({
    queryKey: ['seller', user?.id, 'company'],
    enabled: user?.role === 'seller',
    queryFn: async ({ signal }) => {
      const result = await session.api.GET('/api/v1/seller/company', { signal });
      if (result.response.status === 404) return null;
      return unwrap(result);
    },
  });
}
export function useListings(kind: Kind, offset: number, status: Status | '') {
  const { user } = useAuth();
  const { api } = useSession();
  const query = { limit: PAGE_SIZE, offset, ...(status ? { status } : {}) };
  return useQuery({
    queryKey: ['seller', user?.id, kind, 'list', offset, status],
    enabled: user?.role === 'seller',
    queryFn: async ({ signal }) =>
      kind === 'venues'
        ? unwrap(await api.GET('/api/v1/seller/venues', { params: { query }, signal }))
        : unwrap(await api.GET('/api/v1/seller/offers', { params: { query }, signal })),
  });
}
export function useListing(kind: Kind, id: string) {
  const { user } = useAuth();
  const { api } = useSession();
  return useQuery({
    queryKey: ['seller', user?.id, kind, 'detail', id],
    enabled: !!id && user?.role === 'seller',
    queryFn: async ({ signal }) =>
      kind === 'venues'
        ? unwrap(
            await api.GET('/api/v1/seller/venues/{venue_id}', {
              params: { path: { venue_id: id } },
              signal,
            }),
          )
        : unwrap(
            await api.GET('/api/v1/seller/offers/{offer_id}', {
              params: { path: { offer_id: id } },
              signal,
            }),
          ),
  });
}
export function useIntervals(kind: Kind, id: string, offset: number) {
  const { user } = useAuth();
  const { api } = useSession();
  const query = { limit: PAGE_SIZE, offset };
  return useQuery({
    queryKey: ['seller', user?.id, kind, 'intervals', id, offset],
    enabled: !!id && user?.role === 'seller',
    queryFn: async ({ signal }) =>
      kind === 'venues'
        ? unwrap(
            await api.GET('/api/v1/seller/venues/{venue_id}/availability', {
              params: { path: { venue_id: id }, query },
              signal,
            }),
          )
        : unwrap(
            await api.GET('/api/v1/seller/offers/{offer_id}/availability', {
              params: { path: { offer_id: id }, query },
              signal,
            }),
          ),
  });
}
function useSellerMutation<T, R>(
  operation: (api: ReturnType<typeof useSession>['api'], value: T) => Promise<R>,
) {
  const session = useSession();
  const { user } = useAuth();
  const cache = useQueryClient();
  const id = user?.id;
  return useMutation({
    mutationFn: async (value: T) => {
      const current = session.getSnapshot().user;
      if (!id || current?.id !== id || current.role !== 'seller')
        throw new Error('Сессия изменена');
      const result = await operation(session.api, value);
      if (session.getSnapshot().user?.id !== id)
        throw new DOMException('Session changed', 'AbortError');
      return result;
    },
    onSuccess: async () => {
      if (session.getSnapshot().user?.id !== id) return;
      await Promise.all([
        cache.invalidateQueries({ queryKey: ['seller', id] }),
        cache.invalidateQueries({ queryKey: ['catalog'] }),
        cache.invalidateQueries({ queryKey: ['favorites'] }),
      ]);
    },
  });
}
export function useSaveCompany(original: Company | null) {
  return useSellerMutation(async (api, body: S['CompanyWrite']) =>
    original
      ? unwrap(
          await api.PATCH('/api/v1/seller/company', {
            params: { header: header(original.version) },
            body,
          }),
        )
      : unwrap(await api.POST('/api/v1/seller/company', { body })),
  );
}
export function useSaveVenue(original: Venue | null) {
  return useSellerMutation(async (api, body: S['VenueWrite']) =>
    original
      ? unwrap(
          await api.PATCH('/api/v1/seller/venues/{venue_id}', {
            params: { path: { venue_id: original.id }, header: header(original.version) },
            body,
          }),
        )
      : unwrap(await api.POST('/api/v1/seller/venues', { body })),
  );
}
export function useSaveOffer(original: Offer | null) {
  return useSellerMutation(async (api, body: S['OfferWrite']) =>
    original
      ? unwrap(
          await api.PATCH('/api/v1/seller/offers/{offer_id}', {
            params: { path: { offer_id: original.id }, header: header(original.version) },
            body,
          }),
        )
      : unwrap(await api.POST('/api/v1/seller/offers', { body })),
  );
}
export function useStatus(kind: Kind, id: string) {
  return useSellerMutation(async (api, value: { status: Status; version: number }) => {
    const body = { status: value.status };
    const h = header(value.version);
    return kind === 'venues'
      ? unwrap(
          await api.POST('/api/v1/seller/venues/{venue_id}/status', {
            params: { path: { venue_id: id }, header: h },
            body,
          }),
        )
      : unwrap(
          await api.POST('/api/v1/seller/offers/{offer_id}/status', {
            params: { path: { offer_id: id }, header: h },
            body,
          }),
        );
  });
}
export function useAddInterval(kind: Kind, id: string) {
  return useSellerMutation(async (api, body: S['AvailabilityWrite']) =>
    kind === 'venues'
      ? unwrap(
          await api.POST('/api/v1/seller/venues/{venue_id}/availability', {
            params: { path: { venue_id: id } },
            body,
          }),
        )
      : unwrap(
          await api.POST('/api/v1/seller/offers/{offer_id}/availability', {
            params: { path: { offer_id: id } },
            body,
          }),
        ),
  );
}
export function useDeleteInterval(kind: Kind, id: string) {
  return useSellerMutation(async (api, interval: Interval) => {
    const h = header(interval.version);
    const result =
      kind === 'venues'
        ? await api.DELETE('/api/v1/seller/venues/{venue_id}/availability/{interval_id}', {
            params: { path: { venue_id: id, interval_id: interval.id }, header: h },
          })
        : await api.DELETE('/api/v1/seller/offers/{offer_id}/availability/{interval_id}', {
            params: { path: { offer_id: id, interval_id: interval.id }, header: h },
          });
    if (!result.response.ok)
      throw new ApiError(result.response.status, result.error, result.response.headers);
  });
}
