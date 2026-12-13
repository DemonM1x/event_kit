import { AuthShell } from '@/shared/ui/AuthShell';
import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage, unwrap } from '@/api/errors';
import { useForm } from 'react-hook-form';
import type { components } from '@/api/generated/schema';
import type { User } from '@/api/session';
import { useApi, useAuth, useSession } from '@/features/auth/context';
import { profileSchema } from '@/features/auth/schemas/forms';
import { serverErrors, validationErrors } from '@/features/auth/form-errors';
import { FieldError } from '@/features/auth/components/FormFeedback';

type Fields = components['schemas']['UserPatch'];
function ProfileForm({ user }: { user: User }) {
  const session = useSession();
  const cache = useQueryClient();
  const [saved, setSaved] = useState(false);
  const {
    register,
    handleSubmit,
    setError,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<Fields>({ defaultValues: { name: user.name } });
  const submit = handleSubmit(async (values) => {
    setSaved(false);
    const parsed = profileSchema.safeParse(values);
    if (!parsed.success) {
      validationErrors(parsed.error, ['name'], setError);
      return;
    }
    try {
      const updated = await session.updateProfile(parsed.data);
      if (session.getSnapshot().user?.id !== updated.id) return;
      cache.setQueryData(['auth', 'me', user.id], updated);
      reset({ name: updated.name });
      setSaved(true);
    } catch (error) {
      serverErrors(error, ['name'], setError);
    }
  });
  return (
    <AuthShell title="Профиль" description="Управляйте личными данными своего аккаунта.">
      <dl className="profile-details">
        <div>
          <dt>Почта</dt>
          <dd>{user.email}</dd>
        </div>
        <div>
          <dt>Роль</dt>
          <dd>{user.role === 'seller' ? 'Поставщик' : 'Заказчик'}</dd>
        </div>
      </dl>
      <form className="auth-form" noValidate onSubmit={(event) => void submit(event)}>
        <label htmlFor="profile-name">Имя</label>
        <input
          id="profile-name"
          autoComplete="name"
          required
          aria-invalid={!!errors.name}
          aria-describedby={errors.name ? 'profile-name-error' : undefined}
          {...register('name', { onChange: () => setSaved(false) })}
        />
        <FieldError id="profile-name-error" message={errors.name?.message} />
        <FieldError id="profile-error" message={errors.root?.message} />
        <button type="submit" disabled={isSubmitting}>
          Сохранить
        </button>
        {saved && <p role="status">Изменения сохранены.</p>}
      </form>
    </AuthShell>
  );
}

export function ProfilePage() {
  const { user } = useAuth();
  const api = useApi();
  const profile = useQuery({
    queryKey: ['auth', 'me', user?.id],
    enabled: user !== null,
    queryFn: async ({ signal }) => unwrap(await api.GET('/api/v1/me', { signal })),
  });
  if (!user) return null;
  if (profile.isPending) return <p role="status">Загрузка профиля…</p>;
  if (profile.isError)
    return (
      <section>
        <p role="alert">{errorMessage(profile.error)}</p>
        <button type="button" onClick={() => void profile.refetch()}>
          Повторить
        </button>
      </section>
    );
  return <ProfileForm key={user.id} user={profile.data} />;
}
