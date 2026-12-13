import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, unwrap } from '@/api/errors';
import { useAuth, useSession } from '@/features/auth/context';
import type {
  CreateAttempt,
  Inquiry,
  SellerInquiry,
  InquiryStatus,
  ItemStatus,
  SellerDecision,
} from './model';
import { PAGE_SIZE } from './model';

export function useCustomerInquiries(offset: number, status: InquiryStatus | '') {
  const { user } = useAuth();
  const { api } = useSession();
  return useQuery({
    queryKey: ['inquiries', user?.id, 'customer', 'list', offset, status],
    enabled: user?.role === 'customer',
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/inquiries', {
          params: { query: { limit: PAGE_SIZE, offset, ...(status ? { status } : {}) } },
          signal,
        }),
      ),
  });
}
export function useSellerInquiries(offset: number, status: ItemStatus | '') {
  const { user } = useAuth();
  const { api } = useSession();
  return useQuery({
    queryKey: ['inquiries', user?.id, 'seller', 'list', offset, status],
    enabled: user?.role === 'seller',
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/seller/inquiries', {
          params: { query: { limit: PAGE_SIZE, offset, ...(status ? { status } : {}) } },
          signal,
        }),
      ),
  });
}
export function useCustomerInquiry(id: string) {
  const { user } = useAuth();
  const { api } = useSession();
  return useQuery({
    queryKey: ['inquiries', user?.id, 'customer', 'detail', id],
    enabled: user?.role === 'customer' && !!id,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/inquiries/{inquiry_id}', {
          params: { path: { inquiry_id: id } },
          signal,
        }),
      ),
  });
}
export function useSellerInquiry(id: string) {
  const { user } = useAuth();
  const { api } = useSession();
  return useQuery({
    queryKey: ['inquiries', user?.id, 'seller', 'detail', id],
    enabled: user?.role === 'seller' && !!id,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/api/v1/seller/inquiries/{item_id}', {
          params: { path: { item_id: id } },
          signal,
        }),
      ),
  });
}
function useInquiryMutation<T, R extends Inquiry | SellerInquiry>(
  role: 'customer' | 'seller',
  operation: (api: ReturnType<typeof useSession>['api'], value: T) => Promise<R>,
) {
  const session = useSession();
  const { user } = useAuth();
  const cache = useQueryClient();
  const userId = user?.id;
  return useMutation({
    retry: false,
    mutationFn: async (value: T) => {
      const current = session.getSnapshot().user;
      if (!userId || current?.id !== userId || current.role !== role)
        throw new Error('Сессия изменена.');
      const result = await operation(session.api, value);
      if (session.getSnapshot().user?.id !== userId)
        throw new DOMException('Session changed', 'AbortError');
      return result;
    },
    onSuccess: (result) => {
      if (session.getSnapshot().user?.id !== userId) return;
      cache.setQueryData(['inquiries', userId, role, 'detail', result.id], result);
      void cache.invalidateQueries({ queryKey: ['inquiries', userId] });
      if (role === 'customer')
        void cache.invalidateQueries({ queryKey: ['events', userId, 'list'] });
    },
    onError: (error) => {
      if (session.getSnapshot().user?.id !== userId) return;
      if (error instanceof ApiError && error.status === 409) {
        void cache.invalidateQueries({ queryKey: ['inquiries', userId] });
        if (role === 'customer') {
          void cache.invalidateQueries({ queryKey: ['events', userId] });
          void cache.invalidateQueries({ queryKey: ['recommendations', userId] });
        }
      }
    },
  });
}
export function useCreateInquiry(eventId: string) {
  return useInquiryMutation('customer', async (api, attempt: CreateAttempt) =>
    unwrap(
      await api.POST('/api/v1/events/{event_id}/inquiries', {
        params: { path: { event_id: eventId }, header: { 'Idempotency-Key': attempt.key } },
        body: attempt.body,
      }),
    ),
  );
}
export function useCancelInquiry(id: string) {
  return useInquiryMutation('customer', async (api, version: number) =>
    unwrap(
      await api.POST('/api/v1/inquiries/{inquiry_id}/cancel', {
        params: { path: { inquiry_id: id }, header: { 'If-Match': `"${version}"` } },
      }),
    ),
  );
}
export function useDecideInquiry(id: string) {
  return useInquiryMutation(
    'seller',
    async (api, value: { version: number; body: SellerDecision }) =>
      unwrap(
        await api.POST('/api/v1/seller/inquiries/{item_id}/decision', {
          params: { path: { item_id: id }, header: { 'If-Match': `"${value.version}"` } },
          body: value.body,
        }),
      ),
  );
}
