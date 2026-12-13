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
    icon: 'venue',
    title: 'Моя компания',
    description: 'Информация о компании и её площадках.',
  },
  {
    icon: 'box',
    title: 'Предложения',
    description: 'Товары, оборудование и услуги для мероприятий.',
  },
  {
    icon: 'calendar',
    title: 'Календарь и заявки',
    description: 'Управление доступностью и запросами клиентов.',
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
          <p>Ваш аккаунт готов к работе. Пока вы можете управлять личным профилем.</p>
          <ButtonLink variant="light" to="/profile">
            Редактировать профиль<Icon name="arrow" />
          </ButtonLink>
        </div>
        <Icon name="spark" className="dashboard-star" />
      </div>
      <div className="section-heading dashboard-heading">
        <div>
          <h2>Возможности кабинета</h2>
          <p>Эти разделы находятся в разработке.</p>
        </div>
      </div>
      <div className="step-grid">
        {(seller ? sellerModules : customerModules).map((module) => (
          <article className="step-card dashboard-module" key={module.title}>
            <div className="step-top">
              <span className="step-icon">
                <Icon name={module.icon} />
              </span>
              <span className="tag">Скоро</span>
            </div>
            <h3>{module.title}</h3>
            <p>{module.description}</p>
          </article>
        ))}
      </div>
    </section>
  );
}
