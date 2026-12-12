import { Link } from 'react-router';
import { useAuth } from '@/features/auth/context';

export function DashboardPage() {
  const { user } = useAuth();
  if (!user) return null;
  const seller = user.role === 'seller';
  return (
    <section>
      <h1>{seller ? 'Кабинет поставщика' : 'Кабинет заказчика'}</h1>
      <p>Здравствуйте, {user.name}!</p>
      <p className="notice">
        Авторизация подключена.{' '}
        {seller
          ? 'Управление компанией и предложениями появится на этапе F5.'
          : 'Конструктор мероприятий появится на этапе F4.'}
      </p>
      <Link to="/profile">Редактировать профиль</Link>
    </section>
  );
}
