import { Link } from 'react-router';
import { Icon } from './Icon';

export function Brand() {
  return (
    <Link className="brand" to="/" aria-label="EventKit — главная">
      <Icon name="spark" className="brand-mark" />
      EventKit<span>.</span>
    </Link>
  );
}
