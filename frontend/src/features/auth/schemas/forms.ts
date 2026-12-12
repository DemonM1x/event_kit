import { z } from 'zod';

const email = z
  .string()
  .trim()
  .toLowerCase()
  .max(254, 'Не более 254 символов')
  .email('Введите корректную почту');
const name = z.string().trim().min(2, 'Не менее 2 символов').max(100, 'Не более 100 символов');
function password(min: number) {
  return z
    .string()
    .refine(
      (value) => [...value].length >= min && [...value].length <= 128,
      `От ${min} до 128 символов`,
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
  email,
  password: password(12),
  role: z.enum(['customer', 'seller']),
});
export const profileSchema = z.object({ name });
