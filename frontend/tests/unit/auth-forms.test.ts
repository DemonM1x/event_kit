import { describe, expect, it } from 'vitest';
import { loginSchema, profileSchema, registerSchema } from '@/features/auth/schemas/forms';

const valid = {
  name: 'Ирина Пример',
  email: ' IRINA@EXAMPLE.COM ',
  password: ' valid-password ',
  role: 'customer',
};
describe('auth form schemas', () => {
  it('normalizes email without modifying password', () => {
    expect(registerSchema.parse(valid)).toMatchObject({
      email: 'irina@example.com',
      password: valid.password,
    });
  });
  it('rejects unknown registration domain zones without blocking existing accounts', () => {
    for (const address of ['1@mail.comcom', 'user@example.ruru', 'user@example.cmo']) {
      expect(registerSchema.safeParse({ ...valid, email: address }).success).toBe(false);
      expect(loginSchema.safeParse({ email: address, password: 'valid-password' }).success).toBe(true);
    }
  });
  it('accepts standard and long public domain zones', () => {
    for (const address of [
      '1@mail.ru',
      'user@example.com',
      'user@example.co.uk',
      'user@example.technology',
    ]) {
      expect(registerSchema.safeParse({ ...valid, email: address }).success).toBe(true);
    }
  });
  it('rejects short registration passwords and unknown roles', () => {
    expect(registerSchema.safeParse({ ...valid, password: '1234567' }).success).toBe(false);
    expect(registerSchema.safeParse({ ...valid, password: '12345678' }).success).toBe(true);
    expect(registerSchema.safeParse({ ...valid, password: '😀'.repeat(7) }).success).toBe(false);
    expect(registerSchema.safeParse({ ...valid, password: '😀'.repeat(8) }).success).toBe(true);
    expect(registerSchema.safeParse({ ...valid, role: 'admin' }).success).toBe(false);
  });
  it('does not impose registration minimum on login', () => {
    expect(loginSchema.safeParse({ email: valid.email, password: 'a' }).success).toBe(true);
  });
  it('rejects password control characters and counts Unicode code points', () => {
    expect(loginSchema.safeParse({ email: valid.email, password: 'a\n' }).success).toBe(false);
    expect(registerSchema.safeParse({ ...valid, password: '😀'.repeat(128) }).success).toBe(true);
    expect(registerSchema.safeParse({ ...valid, password: '😀'.repeat(129) }).success).toBe(false);
  });
  it('rejects blank profile names', () => {
    expect(profileSchema.safeParse({ name: '  ' }).success).toBe(false);
  });
});
