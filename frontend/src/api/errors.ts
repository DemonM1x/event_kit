import { z } from 'zod';
import type { components } from './generated/schema';

const errorSchema = z.object({
  error: z.object({
    code: z.string(),
    message: z.string(),
    request_id: z.string(),
    details: z.array(z.object({ field: z.string(), code: z.string(), message: z.string() })),
  }),
});

export class ApiError extends Error {
  readonly code: string;
  readonly details: components['schemas']['ErrorDetail'][];
  readonly requestId: string | null;
  readonly retryAfter: string | null;
  constructor(
    readonly status: number,
    payload?: unknown,
    headers?: Headers,
  ) {
    const parsed = errorSchema.safeParse(payload);
    const body = parsed.success ? parsed.data.error : undefined;
    super(body?.message ?? 'Не удалось выполнить запрос. Попробуйте ещё раз.');
    this.name = 'ApiError';
    this.code = body?.code ?? 'HTTP_ERROR';
    this.details = body?.details ?? [];
    this.requestId = body?.request_id ?? headers?.get('X-Request-ID') ?? null;
    this.retryAfter = headers?.get('Retry-After') ?? null;
  }
}

export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (!result.response.ok || result.data === undefined) {
    throw new ApiError(result.response.status, result.error, result.response.headers);
  }
  return result.data;
}

export function errorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return 'Не удалось связаться с сервером. Попробуйте ещё раз.';
  switch (error.code) {
    case 'INVALID_CREDENTIALS':
      return 'Неверная почта или пароль.';
    case 'EMAIL_ALREADY_EXISTS':
      return 'Аккаунт с такой почтой уже существует.';
    case 'UNAUTHENTICATED':
      return 'Сессия завершена. Войдите снова.';
    case 'CSRF_FAILED':
      return 'Не удалось подтвердить безопасность запроса. Повторите действие.';
    case 'VALIDATION_ERROR':
      return 'Проверьте заполненные поля.';
  }
  if (error.status === 429) return 'Слишком много запросов. Попробуйте позже.';
  if (error.status === 403) return 'Недостаточно прав для этого действия.';
  if (error.status >= 500) return 'Сервис временно недоступен. Попробуйте позже.';
  return error.message;
}
