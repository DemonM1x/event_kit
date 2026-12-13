import { z } from 'zod';
import emailTlds from './email-tlds.json';

const email = z
  .string()
  .trim()
  .toLowerCase()
  .max(254, 'Не более 254 символов')
  .email('Введите корректную почту');
const knownTlds = new Set(emailTlds);
export const REGISTRATION_PASSWORD_MIN = 8;
export const REGISTRATION_PASSWORD_LENGTH = `От ${REGISTRATION_PASSWORD_MIN} до 128 символов`;
const registrationEmail = email.refine((value) => {
  // Preserve the existing format error instead of replacing it with a TLD error.
  if (!email.safeParse(value).success) return true;
  const domain = value.slice(value.lastIndexOf('@') + 1);
  const tld = domain.split('.').at(-1);
  return tld !== undefined && knownTlds.has(tld);
}, 'Проверьте доменную зону электронной почты');
const name = z.string().trim().min(2, 'Не менее 2 символов').max(100, 'Не более 100 символов');
function password(min: number) {
  return z
    .string()
    .refine(
      (value) => [...value].length >= min && [...value].length <= 128,
      min === REGISTRATION_PASSWORD_MIN ? REGISTRATION_PASSWORD_LENGTH : `От ${min} до 128 символов`,
    )
    .refine((value) => new TextEncoder().encode(value).length <= 512, 'Пароль слишком длинный')
    .refine(
      (value) =>
        ![...value].some((char) => {
          const code = char.codePointAt(0) ?? 0;
          return code < 32 || (code >= 127 && code <= 159);
        }),
      'Пароль содержит недопустимые символы',
    );
}
export const loginSchema = z.object({ email, password: password(1) });
export const registerSchema = z.object({
  name,
  email: registrationEmail,
  password: password(REGISTRATION_PASSWORD_MIN),
  role: z.enum(['customer', 'seller']),
});
export const profileSchema = z.object({ name });
