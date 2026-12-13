import { AuthShell } from '@/shared/ui/AuthShell';
import { useForm } from 'react-hook-form';
import { Link, useLocation, useNavigate } from 'react-router';
import type { components } from '@/api/generated/schema';
import { useSession } from '@/features/auth/context';
import { loginSchema } from '@/features/auth/schemas/forms';
import { serverErrors, validationErrors } from '@/features/auth/form-errors';
import { FieldError } from '@/features/auth/components/FormFeedback';
import { roleHome } from '@/features/auth/routes';

type Fields = components['schemas']['LoginRequest'];
const fieldNames = ['email', 'password'] as const;

export function LoginPage() {
  const session = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<Fields>();
  const submit = handleSubmit(async (values) => {
    const parsed = loginSchema.safeParse(values);
    if (!parsed.success) {
      validationErrors(parsed.error, fieldNames, setError);
      return;
    }
    try {
      const user = await session.login(parsed.data);
      // Never use arbitrary URLs from navigation state.
      const from: unknown = location.state?.from;
      const destination = from === '/profile' ? '/profile' : roleHome(user.role);
      void navigate(destination, { replace: true });
    } catch (error) {
      serverErrors(error, fieldNames, setError);
    }
  });
  return (
    <AuthShell
      title="Вход в EventKit"
      description="Войдите, чтобы продолжить работу с мероприятиями."
    >
      {location.state?.registered === true && <p role="status">Аккаунт создан. Теперь войдите.</p>}
      {!session.supportsRefresh && (
        <p className="notice">
          Этот браузер не поддерживает безопасное восстановление сессии. После истечения токена или
          перезагрузки потребуется повторный вход.
        </p>
      )}
      <form className="auth-form" noValidate onSubmit={(event) => void submit(event)}>
        <label htmlFor="login-email">Электронная почта</label>
        <input
          id="login-email"
          type="email"
          autoComplete="email"
          required
          aria-invalid={!!errors.email}
          aria-describedby={errors.email ? 'login-email-error' : undefined}
          {...register('email')}
        />
        <FieldError id="login-email-error" message={errors.email?.message} />
        <label htmlFor="login-password">Пароль</label>
        <input
          id="login-password"
          type="password"
          autoComplete="current-password"
          required
          aria-invalid={!!errors.password}
          aria-describedby={errors.password ? 'login-password-error' : undefined}
          {...register('password')}
        />
        <FieldError id="login-password-error" message={errors.password?.message} />
        <FieldError id="login-error" message={errors.root?.message} />
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Входим…' : 'Войти'}
        </button>
      </form>
      <p>
        Нет аккаунта? <Link to="/register">Зарегистрироваться</Link>
      </p>
    </AuthShell>
  );
}
