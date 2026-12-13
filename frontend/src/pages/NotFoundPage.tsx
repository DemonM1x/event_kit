import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';

export function NotFoundPage() {
  return (
    <section className="not-found">
      <div className="not-found-art" aria-hidden="true">
        4<Icon name="spark" />4
      </div>
      <p className="eyebrow">Ошибка 404</p>
      <h1>Страница не найдена</h1>
      <p className="intro">Проверьте адрес или вернитесь на главную.</p>
      <ButtonLink to="/">
        На главную
        <Icon name="arrow" />
      </ButtonLink>
    </section>
  );
}
