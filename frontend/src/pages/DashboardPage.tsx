import { useAuth } from '@/features/auth/context';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';

const customerModules = [
  {
    icon: 'calendar',
    title: 'Мои мероприятия',
    description: 'Планирование событий и управление их параметрами.',
  },
  {
    icon: 'layers',
    title: 'Подбор комплектов',
    description: 'Сравнение площадок, оборудования и услуг.',
  },
  {
    icon: 'box',
    title: 'Мои заявки',
    description: 'Отслеживание ответов от поставщиков.',
  },
] as const;
const sellerModules = [
  {
    icon: 'box',
    title: 'Входящие заявки',
    description: 'Просмотр и обработка запросов заказчиков.',
  },
  {
    icon: 'venue',
    title: 'Моя компания',
    description: 'Информация о компании и её площадках.',
  },
  {
    icon: 'box',
    title: 'Мои предложения',
    description: 'Товары, оборудование и услуги для мероприятий.',
  },
  {
    icon: 'calendar',
    title: 'Мои площадки',
    description: 'Управление площадками и календарём доступности.',
  },
] as const;

export function DashboardPage() {
  const { user } = useAuth();
  if (!user) return null;
  const seller = user.role === 'seller';
  return (
    <section className="dashboard" aria-labelledby="dashboard-title">
      <p className="eyebrow">Ваше пространство</p>
      <h1 id="dashboard-title">{seller ? 'Кабинет поставщика' : 'Кабинет заказчика'}</h1>
      <div className="dashboard-welcome">
        <div>
          <p className="eyebrow">Добро пожаловать</p>
          <h2>{`Здравствуйте,\u00a0${user.name}!`}</h2>
          <p>
            {seller
              ? 'Управляйте компанией, публикуйте площадки и предложения.'
              : 'Планируйте мероприятия, сохраняйте параметры и изучайте каталог.'}
          </p>
          <ButtonLink variant="light" to="/profile">
            Редактировать профиль
            <Icon name="arrow" />
          </ButtonLink>
        </div>
        <Icon name="spark" className="dashboard-star" />
      </div>
      <div className="dashboard-catalog-actions">
        {!seller && (
          <ButtonLink to="/customer/events/new">
            Создать мероприятие
            <Icon name="arrow" />
          </ButtonLink>
        )}
        <ButtonLink to="/venues" variant="secondary">
          Каталог площадок
          <Icon name="arrow" />
        </ButtonLink>
        <ButtonLink to="/offers" variant="secondary">
          Оборудование и услуги
          <Icon name="arrow" />
        </ButtonLink>
        {!seller && (
          <ButtonLink to="/customer/favorites" variant="secondary">
            Избранное
            <Icon name="arrow" />
          </ButtonLink>
        )}
      </div>
      <div className="section-heading dashboard-heading">
        <div>
          <h2>Возможности кабинета</h2>
          <p>
            {seller
              ? 'Управляйте своими предложениями и доступностью.'
              : 'Создавайте мероприятия и подбирайте совместимые комплекты.'}
          </p>
        </div>
      </div>
      <div className="step-grid">
        {(seller ? sellerModules : customerModules).map((module) => (
          <article className="step-card dashboard-module" key={module.title}>
            <div className="step-top">
              <span className="step-icon">
                <Icon name={module.icon} />
              </span>
              <span className="tag">Доступно</span>
            </div>
            <h3>{module.title}</h3>
            <p>{module.description}</p>
            {seller && (
              <ButtonLink
                to={
                  module.title === 'Моя компания'
                    ? '/seller/company'
                    : module.title === 'Мои площадки'
                      ? '/seller/venues'
                      : module.title === 'Входящие заявки'
                        ? '/seller/inquiries'
                        : '/seller/offers'
                }
                variant="secondary"
                className="event-module-link"
              >
                Открыть <Icon name="arrow" />
              </ButtonLink>
            )}
            {!seller && (
              <ButtonLink
                to={module.title === 'Мои заявки' ? '/customer/inquiries' : '/customer/events'}
                variant="secondary"
                className="event-module-link"
              >
                {module.title === 'Подбор комплектов' ? 'Выбрать мероприятие' : 'Открыть'}{' '}
                <Icon name="arrow" />
              </ButtonLink>
            )}
          </article>
        ))}
      </div>
    </section>
  );
}
