import type { User } from '@/api/session';

export function roleHome(role: User['role']) {
  return role === 'seller' ? '/seller' : '/customer';
}

// Only internal, explicitly permitted destinations can be used after login.
export function postLoginPath(role: User['role'], from: unknown): string {
  if (from === '/profile' || from === '/venues') return from;
  if (
    typeof from === 'string' &&
    /^\/venues\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(from)
  )
    return from;
  if (role === 'customer' && typeof from === 'string') {
    if (
      /^\/customer\/inquiries\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
        from,
      )
    )
      return from;
    if (
      /^\/customer\/events\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/recommendations\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/bundles\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/inquiry$/i.test(
        from,
      )
    )
      return from;
    if (
      [
        '/customer/favorites',
        '/customer/events',
        '/customer/events/new',
        '/customer/inquiries',
      ].includes(from)
    )
      return from;
    if (
      /^\/customer\/events\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?:\/(?:edit|venues|recommendations(?:\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?))?$/i.test(
        from,
      )
    )
      return from;
  }
  if (role === 'seller' && typeof from === 'string') {
    if (
      [
        '/seller/company',
        '/seller/inquiries',
        '/seller/venues',
        '/seller/venues/new',
        '/seller/offers',
        '/seller/offers/new',
      ].includes(from)
    )
      return from;
    if (
      /^\/seller\/(?:venues|offers|inquiries)\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
        from,
      )
    )
      return from;
  }
  return roleHome(role);
}
