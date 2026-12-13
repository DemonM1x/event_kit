import { Link } from 'react-router';
import { useAuth } from '@/features/auth/context';
import { roleHome } from '@/features/auth/routes';
import { KitPreview } from '@/features/home/components/KitPreview';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';

const steps = [
  {
    number: '01',
    icon: 'calendar',
    title: 'Расскажите о событии',
    description: 'Укажите формат, дату, количество гостей и бюджет мероприятия.',
  },
  {
    number: '02',
    icon: 'venue',
    title: 'Найдите подходящее',
    description: 'Подберите площадку, оборудование и услуги с учётом ваших требований.',
  },
  {
    number: '03',
    icon: 'layers',
    title: 'Соберите комплект',
    description: 'Сравните варианты организации и оцените общую стоимость.',
  },
] as const;

export function HomePage() {
  const { user, status } = useAuth();
  const destination = user ? roleHome(user.role) : '/register';
  return (
    <div className="home-page">
      <section className="hero" aria-labelledby="home-title">
        <div className="hero-copy">
          <p className="eyebrow">
            <Icon name="spark" /> Новый подход к организации событий
          </p>
          <h1 id="home-title">
            Соберите мероприятие <span>в одном месте</span>
          </h1>
          <p className="intro">
            Площадки, оборудование и услуги, которые подходят друг другу и вашему бюджету.
            Планируйте события проще с EventKit.
          </p>
          <div className="hero-actions">
            {status === 'loading' ? (
              <span className="muted" role="status">
                Проверяем сессию…
              </span>
            ) : (
              <ButtonLink to={destination}>
                {user ? 'Перейти в личный кабинет' : 'Создать аккаунт'}
                <Icon name="arrow" />
              </ButtonLink>
            )}
            <ButtonLink variant="secondary" to="/venues">
              Открыть каталог
              <Icon name="arrow" />
            </ButtonLink>
            <a className="catalog-how-link" href="#how-it-works">
              Как это работает
            </a>
          </div>
          <p className="hero-note">
            <span className="status-dot" /> Каталог площадок, оборудования и услуг уже доступен.
          </p>
        </div>
        <KitPreview />
      </section>
      <section id="how-it-works" className="steps-section" aria-labelledby="steps-title">
        <div className="section-heading">
          <div>
            <p className="eyebrow">Как устроен EventKit</p>
            <h2 id="steps-title">От идеи до мероприятия.</h2>
          </div>
          <p>Планируемый сценарий: три шага вместо десятков разрозненных поисков.</p>
        </div>
        <div className="step-grid">
          {steps.map((step) => (
            <article className="step-card" key={step.number}>
              <div className="step-top">
                <span className="step-icon">
                  <Icon name={step.icon} />
                </span>
                <span className="step-number">{step.number}</span>
              </div>
              <h3>{step.title}</h3>
              <p>{step.description}</p>
            </article>
          ))}
        </div>
      </section>
      <section className="partner-banner" aria-labelledby="partner-title">
        <div>
          <p className="eyebrow">Для поставщиков</p>
          <h2 id="partner-title">Станьте частью события.</h2>
          <p>
            Создайте аккаунт поставщика, чтобы в будущем размещать предложения и получать заявки от
            организаторов.
          </p>
        </div>
        {user ? (
          <ButtonLink variant="light" to={roleHome(user.role)}>
            Открыть кабинет
            <Icon name="arrow" />
          </ButtonLink>
        ) : (
          <div className="partner-actions">
            <ButtonLink variant="light" to="/register?role=seller">
              Стать партнёром
              <Icon name="arrow" />
            </ButtonLink>
            <Link className="partner-login" to="/login">
              Уже есть аккаунт?
            </Link>
          </div>
        )}
      </section>
    </div>
  );
}
