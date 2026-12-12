import { useEffect, useState, type PropsWithChildren } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Session } from '@/api/session';
import { useConfig } from '@/shared/config/context';
import { SessionContext } from './context';

export function SessionProvider({ children }: PropsWithChildren) {
  const cache = useQueryClient();
  const config = useConfig();
  const [session] = useState(() => new Session(cache, config));
  useEffect(() => {
    const disconnect = session.connect();
    void session.start();
    return disconnect;
  }, [session]);
  return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;
}
