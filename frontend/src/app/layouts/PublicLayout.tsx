import { useState } from 'react';
import { Link, Outlet, useNavigate } from 'react-router';
import { useAuth, useSession } from '@/features/auth/context';
import { roleHome } from '@/features/auth/routes';
import { errorMessage } from '@/api/errors';

export function PublicLayout() {
  const auth = useAuth();
  const session = useSession();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function logout() {
    setBusy(true);
    setError('');
    try {
      await session.logout();
      void navigate('/login', { replace: true });
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <a className="skip-link" href="#main">
        К содержанию
      </a>
      <header className="site-header">
        <div className="container header-content">
          <Link className="brand" to="/">
            EventKit<span>.</span>
          </Link>
          <nav className="auth-nav" aria-label="Основная навигация">
            <Link to="/">Главная</Link>
            {auth.user ? (
              <>
                <Link to={roleHome(auth.user.role)}>Личный кабинет</Link>
                <Link to="/profile">Профиль</Link>
                <button type="button" disabled={busy} onClick={() => void logout()}>
                  {busy ? 'Выходим…' : 'Выйти'}
                </button>
              </>
            ) : auth.status === 'loading' ? (
              <span role="status">Проверяем сессию…</span>
            ) : (
              <>
                <Link to="/login">Войти</Link>
                <Link to="/register">Регистрация</Link>
              </>
            )}
          </nav>
        </div>
      </header>
      <main id="main" className="container main-content" tabIndex={-1}>
        {error && auth.user && (
          <p role="alert" className="field-error">
            {error}
          </p>
        )}
        <Outlet />
      </main>
      <footer className="container site-footer">EventKit · среда разработки</footer>
    </>
  );
}
