import { createContext, useContext, useSyncExternalStore } from 'react';
import type { Session } from '@/api/session';

export const SessionContext = createContext<Session | null>(null);

export function useSession() {
  const session = useContext(SessionContext);
  if (!session) throw new Error('SessionProvider is missing');
  return session;
}

export function useAuth() {
  const session = useSession();
  return useSyncExternalStore(session.subscribe, session.getSnapshot);
}

export function useApi() {
  return useSession().api;
}
