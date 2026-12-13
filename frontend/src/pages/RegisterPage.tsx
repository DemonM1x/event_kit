import { AuthShell } from '@/shared/ui/AuthShell';
import { useForm } from 'react-hook-form';
import { Link, useNavigate, useSearchParams } from 'react-router';
import type { components } from '@/api/generated/schema';
import { useSession } from '@/features/auth/context';
import {
  REGISTRATION_PASSWORD_LENGTH,
  REGISTRATION_PASSWORD_MIN,
  registerSchema,
} from '@/features/auth/schemas/forms';
import { serverErrors, validationErrors } from '@/features/auth/form-errors';
import { FieldError } from '@/features/auth/components/FormFeedback';

type Fields = components['schemas']['RegisterRequest'];
const fieldNames = ['name', 'email', 'password', 'role'] as const;

export function RegisterPage() {
  const session = useSession();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const {
    register,
    handleSubmit,
    setError,
    clearErrors,
    getValues,
    formState: { errors, isSubmitting },
  } = useForm<Fields>({
    defaultValues: { role: searchParams.get('role') === 'seller' ? 'seller' : 'customer' },
  });
  const passwordLengthError = errors.password?.message === REGISTRATION_PASSWORD_LENGTH;
  const submit = handleSubmit(async (values) => {
    const parsed = registerSchema.safeParse(values);
    if (!parsed.success) {
      validationErrors(parsed.error, fieldNames, setError);
      return;
    }
    try {
      await session.register(parsed.data);
      void navigate('/login', { replace: true, state: { registered: true } });
    } catch (error) {
      serverErrors(error, fieldNames, setError);
    }
  });
  return (
    <AuthShell
      title="Регистрация"
      description="Выберите тип аккаунта и создайте своё пространство в EventKit."
    >
      <form className="auth-form" noValidate onSubmit={(event) => void submit(event)}>
        <label htmlFor="register-name">Имя</label>
        <input
          id="register-name"
          autoComplete="name"
          required
          aria-invalid={!!errors.name}
          aria-describedby={errors.name ? 'register-name-error' : undefined}
          {...register('name')}
        />
        <FieldError id="register-name-error" message={errors.name?.message} />
        <label htmlFor="register-email">Электронная почта</label>
        <input
          id="register-email"
          type="email"
          autoComplete="email"
          required
          aria-invalid={!!errors.email}
          aria-describedby={errors.email ? 'register-email-error' : undefined}
          {...register('email')}
        />
        <FieldError id="register-email-error" message={errors.email?.message} />
        <label htmlFor="register-password">Пароль</label>
        <input
          id="register-password"
          type="password"
          autoComplete="new-password"
          required
          aria-invalid={!!errors.password}
          aria-describedby={
            errors.password && !passwordLengthError
              ? 'password-hint register-password-error'
              : 'password-hint'
          }
          {...register('password', {
            onChange: () => {
              if (passwordLengthError) {
                const length = [...getValues('password')].length;
                if (length >= REGISTRATION_PASSWORD_MIN && length <= 128) clearErrors('password');
              }
            },
          })}
        />
        <small
          id="password-hint"
          className={passwordLengthError ? 'field-error' : undefined}
          role={passwordLengthError ? 'alert' : undefined}
        >
          {REGISTRATION_PASSWORD_LENGTH}
        </small>
        {!passwordLengthError && (
          <FieldError id="register-password-error" message={errors.password?.message} />
        )}
        <label htmlFor="register-role">Тип аккаунта</label>
        <select
          id="register-role"
          aria-invalid={!!errors.role}
          aria-describedby={errors.role ? 'register-role-error' : undefined}
          {...register('role')}
        >
          <option value="customer">Заказчик — организую мероприятие</option>
          <option value="seller">Поставщик — предлагаю товары или услуги</option>
        </select>
        <FieldError id="register-role-error" message={errors.role?.message} />
        <FieldError id="register-error" message={errors.root?.message} />
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Создаём аккаунт…' : 'Создать аккаунт'}
        </button>
      </form>
      <p>
        Уже есть аккаунт? <Link to="/login">Войти</Link>
      </p>
    </AuthShell>
  );
}
