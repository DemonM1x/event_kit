import type { User } from '@/api/session';

export function roleHome(role: User['role']) {
  return role === 'seller' ? '/seller' : '/customer';
}
