import { useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router';
import { useAuth, useSession } from '@/features/auth/context';
import { roleHome } from '@/features/auth/routes';
import { errorMessage } from '@/api/errors';
import { Brand } from '@/shared/ui/Brand';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';

export function PublicLayout() {
  const auth = useAuth();
  const session = useSession();
  const navigate = useNavigate();
  const location = useLocation();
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
        <div
          className={
            auth.user ? 'container header-content header-content--signed-in' : 'container header-content'
          }
        >
          <Brand />
          <nav className="auth-nav" aria-label="Основная навигация">
            <NavLink className="nav-link" to="/" end>
              Главная
            </NavLink>
            <NavLink className="nav-link" to="/venues">
              Площадки
            </NavLink>
            <NavLink className="nav-link" to="/offers">
              Оборудование и услуги
            </NavLink>
            {auth.user?.role === 'customer' && (
              <>
                <NavLink className="nav-link" to="/customer/events">
                  Мои мероприятия
                </NavLink>
                <NavLink className="nav-link" to="/customer/inquiries">
                  Мои заявки
                </NavLink>
                <NavLink className="nav-link" to="/customer/favorites">
                  Избранное
                </NavLink>
              </>
            )}
            {auth.user?.role === 'seller' && (
              <>
                <NavLink className="nav-link" to="/seller/inquiries">
                  Входящие заявки
                </NavLink>
                <NavLink className="nav-link" to="/seller/company">
                  Компания
                </NavLink>
                <NavLink className="nav-link" to="/seller/venues">
                  Мои площадки
                </NavLink>
                <NavLink className="nav-link" to="/seller/offers">
                  Мои предложения
                </NavLink>
              </>
            )}
            {auth.user ? (
              <>
                <NavLink className="nav-link" to={roleHome(auth.user.role)} end>
                  Личный кабинет
                </NavLink>
                <NavLink className="nav-link" to="/profile">
                  Профиль
                </NavLink>
              </>
            ) : auth.status === 'loading' ? (
              <span className="muted" role="status">
                Проверяем сессию…
              </span>
            ) : (
              <>
                <NavLink className="nav-link" to="/login">
                  Войти
                </NavLink>
                <ButtonLink to="/register">
                  Регистрация
                  <Icon name="arrow" />
                </ButtonLink>
              </>
            )}
          </nav>
          {auth.user && (
            <button
              className="button button--secondary logout-button"
              type="button"
              disabled={busy}
              onClick={() => void logout()}
            >
              {busy ? 'Выходим…' : 'Выйти'}
              <Icon name="logout" />
            </button>
          )}
        </div>
      </header>
      <main id="main" className="container main-content" tabIndex={-1}>
        {error && auth.user && (
          <p role="alert" className="field-error layout-error">
            {error}
          </p>
        )}
        <div className="page-enter" key={location.pathname}>
          <Outlet />
        </div>
      </main>
      <footer className="site-footer">
        <div className="container footer-content">
          <span className="brand footer-brand">
            <Icon name="spark" className="brand-mark" />
            EventKit<span>.</span>
          </span>
          <p>Место, где складываются события.</p>
          <span>Площадки · Оборудование · Услуги</span>
        </div>
      </footer>
    </>
  );
}
