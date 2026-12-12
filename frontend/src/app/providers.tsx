import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useState, type PropsWithChildren } from 'react';
import { ConfigContext } from '@/shared/config/context';
import type { AppConfig } from '@/shared/config/config';
import { SessionProvider } from '@/features/auth/SessionProvider';

type ProvidersProps = PropsWithChildren<{ config: AppConfig }>;

export function AppProviders({ config, children }: ProvidersProps) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
      }),
  );
  return (
    <ConfigContext.Provider value={config}>
      <QueryClientProvider client={queryClient}>
        <SessionProvider>{children}</SessionProvider>
      </QueryClientProvider>
    </ConfigContext.Provider>
  );
}
