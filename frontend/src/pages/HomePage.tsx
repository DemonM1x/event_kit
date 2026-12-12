import { Link } from 'react-router';
import { useAuth } from '@/features/auth/context';
import { roleHome } from '@/features/auth/routes';

export function HomePage() {
  const { user, status } = useAuth();
  return (
    <section className="hero" aria-labelledby="home-title">
      <p className="eyebrow">Платформа организации мероприятий</p>
      <h1 id="home-title">Соберите мероприятие в одном месте</h1>
      <p className="intro">
        Площадки, товары и услуги для вашего события. EventKit поможет подобрать совместимые
        предложения.
      </p>
      <div className="notice">
        <strong>Авторизация и профиль доступны.</strong>
        <p>Каталог и конструктор мероприятий появятся на следующих этапах.</p>
        {user ? (
          <Link to={roleHome(user.role)}>Перейти в личный кабинет</Link>
        ) : (
          status !== 'loading' && <Link to="/register">Создать аккаунт</Link>
        )}
      </div>
    </section>
  );
}
