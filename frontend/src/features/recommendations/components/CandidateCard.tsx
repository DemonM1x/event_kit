import { Link } from 'react-router';
import { money, requirements } from '@/features/catalog/utils/labels';
import { priorities } from '@/features/events/utils/form';
import { Icon } from '@/shared/ui/Icon';
import { Availability } from './RecommendationState';
import type { Candidate } from '../utils/model';

export function CandidateCard({
  candidate,
  selected,
  disabled,
  onSelect,
}: {
  candidate: Candidate;
  selected: boolean;
  disabled: boolean;
  onSelect: () => void;
}) {
  const { venue } = candidate;
  return (
    <article className={`event-panel rec-candidate${selected ? ' rec-candidate--selected' : ''}`}>
      <div className="rec-card-top">
        <span className="event-icon">
          <Icon name="venue" />
        </span>
        <Availability value={candidate.availability} />
      </div>
      <h2>
        <Link to={`/venues/${venue.id}`}>{venue.title}</Link>
      </h2>
      <p className="muted">
        {venue.address} · До {venue.capacity} гостей
      </p>
      <p className="muted">{venue.company.name}</p>
      <strong className="rec-amount">{money(candidate.estimated_venue_cost_minor)}</strong>
      <p className="muted">
        Предварительная стоимость аренды для мероприятия, не стоимость комплекта.
      </p>
      <details className="rec-disclosure">
        <summary>Включено в аренду</summary>
        {venue.included_items.length ? (
          <ul className="rec-explanations">
            {venue.included_items.map((item) => (
              <li key={item.code}>
                {requirements[item.code]} × {item.quantity}
              </li>
            ))}
          </ul>
        ) : (
          <p>Дополнительная инфраструктура не указана.</p>
        )}
      </details>
      <details className="rec-disclosure">
        <summary>Недостающие требования ({candidate.missing_requirements.length})</summary>
        {candidate.missing_requirements.length ? (
          <ul className="rec-lines">
            {candidate.missing_requirements.map((req) => (
              <li key={req.code}>
                <strong>
                  {requirements[req.code]}: {req.quantity_missing}
                </strong>
                <p className="muted">
                  {priorities[req.priority]} · Нужно: {req.quantity_required}, включено:{' '}
                  {req.quantity_included}
                </p>
                <p>{req.explanation}</p>
              </li>
            ))}
          </ul>
        ) : (
          <p>Площадка закрывает базовые потребности по результатам предварительной оценки.</p>
        )}
      </details>
      <label className="rec-radio">
        <input
          type="radio"
          name="selected-venue"
          checked={selected}
          disabled={disabled || candidate.availability === 'unavailable'}
          onChange={onSelect}
        />{' '}
        Выбрать площадку <span className="rec-sr-only">{venue.title}</span>
      </label>
    </article>
  );
}
