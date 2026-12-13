import type { ReactNode } from 'react';
import { Icon } from './Icon';

export function AuthShell({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section className="auth-shell" aria-labelledby="auth-title">
      <div className="auth-aside">
        <span className="kicker">
          <Icon name="spark" /> EventKit
        </span>
        <div>
          <p className="auth-aside-title">
            Хорошие события
            <br />
            начинаются здесь<span>.</span>
          </p>
          <p>Одна платформа для организаторов и поставщиков.</p>
        </div>
        <div className="auth-art" aria-hidden="true">
          <div className="auth-orbit" />
          <Icon name="spark" className="auth-star" />
          <Icon name="spark" className="auth-star-small" />
        </div>
        <span className="auth-aside-foot">Площадки · Оборудование · Услуги</span>
      </div>
      <div className="auth-panel">
        <p className="eyebrow">Личный кабинет</p>
        <h1 id="auth-title">{title}</h1>
        <p className="auth-description">{description}</p>
        {children}
      </div>
    </section>
  );
}
