import { Link, Navigate, Outlet, useLocation } from 'react-router';
import type { User } from '@/api/session';
import { useAuth, useSession } from '../context';

import { roleHome } from '../routes';

function SessionPending() {
  const auth = useAuth();
  const session = useSession();
  if (auth.status === 'loading') return <p role="status">Проверяем сессию…</p>;
  return (
    <section>
      <p role="alert">Не удалось восстановить сессию.</p>
      <button type="button" onClick={() => void session.retrySession()}>
        Повторить
      </button>{' '}
      <Link to="/login">Войти снова</Link>
    </section>
  );
}

export function RequireAuth({ role }: { role?: User['role'] }) {
  const auth = useAuth();
  const location = useLocation();
  if (auth.status === 'loading' || auth.status === 'unavailable') return <SessionPending />;
  if (!auth.user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (role && auth.user.role !== role) return <Navigate to={roleHome(auth.user.role)} replace />;
  return <Outlet />;
}

export function GuestOnly() {
  const auth = useAuth();
  const location = useLocation();
  if (auth.status === 'loading') return <p role="status">Проверяем сессию…</p>;
  const from: unknown = location.state?.from;
  return auth.user ? (
    <Navigate to={from === '/profile' ? '/profile' : roleHome(auth.user.role)} replace />
  ) : (
    <Outlet />
  );
}
