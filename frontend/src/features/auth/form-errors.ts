import type { FieldValues, Path, UseFormSetError } from 'react-hook-form';
import type { ZodError } from 'zod';
import { ApiError, errorMessage } from '@/api/errors';

export function validationErrors<T extends FieldValues>(
  error: ZodError,
  fields: readonly Path<T>[],
  setError: UseFormSetError<T>,
) {
  for (const issue of error.issues) {
    const field = fields.find((value) => value === issue.path.join('.'));
    if (field) setError(field, { type: 'validation', message: issue.message });
    else setError('root', { message: 'Проверьте заполненные поля.' });
  }
}

export function serverErrors<T extends FieldValues>(
  error: unknown,
  fields: readonly Path<T>[],
  setError: UseFormSetError<T>,
) {
  if (error instanceof ApiError) {
    for (const detail of error.details) {
      const field = fields.find((value) => value === detail.field.replace(/^body\./, ''));
      if (field) setError(field, { type: 'server', message: detail.message });
    }
    if (error.code === 'EMAIL_ALREADY_EXISTS') {
      const email = fields.find((value) => value === 'email');
      if (email) setError(email, { type: 'server', message: errorMessage(error) });
    }
  }
  setError('root', { message: errorMessage(error) });
}
