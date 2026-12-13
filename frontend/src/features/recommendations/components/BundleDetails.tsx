import { Link } from 'react-router';
import { money, priceUnit, requirements } from '@/features/catalog/utils/labels';
import { priorities } from '@/features/events/utils/form';
import { ButtonLink } from '@/shared/ui/ButtonLink';
import { Icon } from '@/shared/ui/Icon';
import { Availability } from './RecommendationState';
import { budgetShare, strategies, type Bundle } from '../utils/model';

export function BundleDetails({ bundle, inquiryPath }: { bundle: Bundle; inquiryPath?: string }) {
  const venue = bundle.lines.find((line) => line.listing_type === 'venue');
  return (
    <article className="event-panel rec-bundle" aria-labelledby={`bundle-${bundle.id}`}>
      <div className="rec-card-top">
        <span className="event-icon">
          <Icon name="layers" />
        </span>
        <Availability value={bundle.availability} />
      </div>
      <h2 id={`bundle-${bundle.id}`}>{strategies[bundle.strategy]}</h2>
      <p>{venue?.title ?? 'Площадка комплекта'}</p>
      <div className="rec-amount">{money(bundle.total_minor)}</div>
      <p className="muted">
        Бюджет на момент подбора: {money(bundle.total_minor + bundle.budget_reserve_minor)}
      </p>
      <div
        className="rec-progress"
        role="progressbar"
        aria-label="Использовано бюджета"
        aria-valuenow={Math.round(budgetShare(bundle))}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <span style={{ width: `${budgetShare(bundle)}%` }} />
      </div>
      <div className="rec-card-top">
        <span className="muted">Резерв: {money(bundle.budget_reserve_minor)}</span>
        <span className="muted">{bundle.score}/100</span>
      </div>
      <p className="muted">
        Поставщиков: {bundle.supplier_count} · Позиции: {bundle.lines.length}
      </p>
      <details className="rec-disclosure" open>
        <summary>Подробная смета</summary>
        <ul className="rec-lines">
          {bundle.lines.map((line) => (
            <li key={`${line.listing_type}:${line.listing_id}`}>
              <div className="rec-card-top">
                <Link
                  to={`/${line.listing_type === 'venue' ? 'venues' : 'offers'}/${line.listing_id}`}
                >
                  {line.title}
                </Link>
                <strong>{money(line.total_minor)}</strong>
              </div>
              <p className="muted">
                {money(line.unit_price_minor)} {priceUnit(line.price_unit)} · Количество:{' '}
                {line.quantity} · Единиц тарификации на исполнение: {line.billing_units}
              </p>
              {line.delivery_minor > 0 && (
                <p className="muted">
                  Доставка включена в итог строки: {money(line.delivery_minor)}
                </p>
              )}
              <Availability value={line.availability} />
              {line.coverage.length > 0 && (
                <p className="muted rec-coverage">
                  Покрытие:{' '}
                  {line.coverage
                    .map((item) => `${requirements[item.code]} × ${item.quantity}`)
                    .join(', ')}
                </p>
              )}
            </li>
          ))}
        </ul>
        <div className="rec-card-top rec-total">
          <strong>Итого по смете</strong>
          <strong>{money(bundle.total_minor)}</strong>
        </div>
        <p className="muted">
          Цены сохранены на момент подбора. Карточка каталога может содержать уже обновлённые
          условия.
        </p>
      </details>
      <details className="rec-disclosure">
        <summary>Требования и покрытие</summary>
        <p className="muted">
          Ниже — потребности и дефицит до подбора внешних предложений. Итоговые незакрытые
          желательные позиции перечислены отдельно.
        </p>
        <ul className="rec-lines">
          {bundle.requirements.map((req) => (
            <li key={req.code}>
              <div className="rec-card-top">
                <strong>{requirements[req.code]}</strong>
                <span className="tag">{priorities[req.priority]}</span>
              </div>
              <p className="muted">
                Нужно: {req.quantity_required} · В площадке: {req.quantity_included} · Дефицит до
                подбора: {req.quantity_missing}
              </p>
              <p>{req.explanation}</p>
            </li>
          ))}
        </ul>
        {bundle.unfulfilled_optional.length > 0 ? (
          <div className="rec-note">
            <strong>Незакрытые желательные требования</strong>
            <ul>
              {bundle.unfulfilled_optional.map((item) => (
                <li key={item.code}>
                  {requirements[item.code]}: {item.quantity}
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="rec-positive">Незакрытых желательных требований нет.</p>
        )}
      </details>
      {bundle.explanations.length > 0 && (
        <details className="rec-disclosure">
          <summary>Почему выбран этот комплект</summary>
          <ul className="rec-explanations">
            {bundle.explanations.map((text, index) => (
              <li key={`${index}:${text}`}>{text}</li>
            ))}
          </ul>
        </details>
      )}
      <div className="iq-bundle-action">
        {inquiryPath ? (
          <ButtonLink to={inquiryPath}>
            Выбрать комплект <Icon name="arrow" />
          </ButtonLink>
        ) : (
          <p className="muted">Отправка заявки недоступна для этого расчёта.</p>
        )}
      </div>
    </article>
  );
}

export function Comparison({ bundles }: { bundles: Bundle[] }) {
  return (
    <section className="event-panel rec-comparison">
      <h2>Сравнение комплектов</h2>
      <p className="muted">
        Оценки, суммы и количество поставщиков получены из сохранённых результатов движка.
      </p>
      <div
        className="rec-table-wrap"
        tabIndex={0}
        role="region"
        aria-label="Таблица сравнения комплектов"
      >
        <table className="rec-table">
          <thead>
            <tr>
              <th scope="col">Критерий</th>
              {bundles.map((bundle) => (
                <th scope="col" key={bundle.id}>
                  {strategies[bundle.strategy]}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">Площадка</th>
              {bundles.map((bundle) => (
                <td key={bundle.id}>
                  {bundle.lines.find((line) => line.listing_type === 'venue')?.title ?? '—'}
                </td>
              ))}
            </tr>
            <tr>
              <th scope="row">Стоимость</th>
              {bundles.map((bundle) => (
                <td key={bundle.id}>{money(bundle.total_minor)}</td>
              ))}
            </tr>
            <tr>
              <th scope="row">Резерв бюджета</th>
              {bundles.map((bundle) => (
                <td key={bundle.id}>{money(bundle.budget_reserve_minor)}</td>
              ))}
            </tr>
            <tr>
              <th scope="row">Оценка</th>
              {bundles.map((bundle) => (
                <td key={bundle.id}>{bundle.score}/100</td>
              ))}
            </tr>
            <tr>
              <th scope="row">Поставщиков</th>
              {bundles.map((bundle) => (
                <td key={bundle.id}>{bundle.supplier_count}</td>
              ))}
            </tr>
            <tr>
              <th scope="row">Доступность</th>
              {bundles.map((bundle) => (
                <td key={bundle.id}>
                  <Availability value={bundle.availability} />
                </td>
              ))}
            </tr>
            <tr>
              <th scope="row">Незакрытые пожелания (видов)</th>
              {bundles.map((bundle) => (
                <td key={bundle.id}>{bundle.unfulfilled_optional.length}</td>
              ))}
            </tr>
            <tr>
              <th scope="row">Детали</th>
              {bundles.map((bundle) => (
                <td key={bundle.id}>
                  <a href={`#bundle-${bundle.id}`}>К смете</a>
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  );
}
