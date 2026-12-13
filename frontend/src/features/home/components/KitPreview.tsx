import { Icon } from '@/shared/ui/Icon';

export function KitPreview() {
  return (
    <div
      className="kit-art"
      role="group"
      aria-label="Иллюстрация будущего конструктора мероприятия"
    >
      <div className="kit-orbit kit-orbit--one" aria-hidden="true" />
      <div className="kit-orbit kit-orbit--two" aria-hidden="true" />
      <Icon name="spark" className="kit-spark" />
      <div className="kit-card">
        <div className="kit-top">
          <span className="kit-label">
            <Icon name="calendar" /> Пример мероприятия
          </span>
          <span className="kit-dot" aria-hidden="true" />
        </div>
        <p className="kit-title">Деловая встреча</p>
        <p className="kit-meta">
          60 гостей <span aria-hidden="true">·</span> 1 день
        </p>
        <div className="kit-list">
          <div className="kit-item">
            <span className="kit-item-icon">
              <Icon name="venue" />
            </span>
            <span>
              <strong>Площадка</strong>
              <small>Пространство для события</small>
            </span>
            <Icon name="check" className="kit-check" />
          </div>
          <div className="kit-item">
            <span className="kit-item-icon">
              <Icon name="box" />
            </span>
            <span>
              <strong>Оборудование</strong>
              <small>Звук, свет и техника</small>
            </span>
            <Icon name="check" className="kit-check" />
          </div>
          <div className="kit-item">
            <span className="kit-item-icon">
              <Icon name="layers" />
            </span>
            <span>
              <strong>Услуги</strong>
              <small>Всё необходимое дополнительно</small>
            </span>
            <Icon name="check" className="kit-check" />
          </div>
        </div>
        <div className="kit-bottom">
          <Icon name="spark" />
          <span>Всё необходимое — в одном комплекте</span>
        </div>
      </div>
      <div className="kit-caption">Концепция конструктора · пример</div>
    </div>
  );
}
