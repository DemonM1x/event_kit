# API: F1

`generated/schema.ts` создаётся только командой `npm run generate:api` из `../contracts/openapi.json`. Файл коммитится. F1 не изменяет контракт и не заменяет сгенерированный файл.

## Использование в feature-модулях

Единый `openapi-fetch` клиент создаётся в `SessionProvider`, доступен через `useApi()` из `@/features/auth/context`. Пример query hook:

```ts
import { useQuery } from '@tanstack/react-query';
import { useApi } from '@/features/auth/context';
import { unwrap } from '@/api/errors';

export function useReference() {
  const api = useApi();
  return useQuery({
    queryKey: ['reference'],
    queryFn: async ({ signal }) => unwrap(await api.GET('/api/v1/reference', { signal })),
  });
}
```

Для приватных запросов передавать `signal` и включать query только после `useAuth().status === 'authenticated'`. Добавлять идентификатор пользователя в query key приватных данных. Ошибки доступны как `ApiError` (`status`, `code`, `details`, `requestId`, `retryAfter`), для UI есть `errorMessage`. `unwrap` предназначен для JSON-ответов; для 204 проверяйте `response.ok`, не требуйте `data`. Не логируйте токены, cookie или пароли.

Transport добавляет Bearer только для защищённых маршрутов по текущему OpenAPI. При добавлении публичных endpoints обновите проверку `isPublic` в `session.ts` вместе с тестом. Access token, CSRF, user и session epoch в памяти; refresh cookie управляется только backend. Cookies отправляются браузером на тот же origin. Header `Origin` описан в OpenAPI, окончательное значение устанавливает браузер. Не создавайте дополнительный HTTP-клиент, не храните токены или приватный query cache в persistent storage.

## Сессия

- Bootstrap: `GET /auth/csrf → POST /auth/refresh → GET /auth/csrf`; AuthResponse уже содержит `user`.
- Register: CSRF, POST, перенаправление на login. Сессия не создаётся.
- Login: CSRF, POST, повторный CSRF. Неверные credentials не запускают refresh.
- Protected 401: один общий refresh внутри вкладки, Web Lock `eventkit-auth-v1` между вкладками; исходный Request клонируется и повторяется максимум один раз с неизменными body и headers, кроме Bearer. 403 не вызывает refresh.
- Auth POST: один дополнительный CSRF retry только при `403 CSRF_FAILED`; другие ответы не повторяются автоматически. После успешного login/refresh CSRF заново привязывается к сессии.
- При отсутствии Web Locks автоматический refresh отключён, в том числе при reload. Пользователь входит вручную.
- Logout: POST с CSRF и при наличии Bearer, подтверждение 204, отмена queries и очистка query cache, BroadcastChannel передаёт только строку `logout`. Ошибки logout отображаются, а не маскируются успешным выходом.
- При смене сессии старые ответы и retry блокируются через epoch. При 401 refresh приватное состояние очищается; недоступность сервера отображается отдельно.
- Защищённые маршруты обеспечивают UX. Проверка ролей/ownership на backend обязательна.

Бизнес-операции с `Idempotency-Key` и `If-Match` должны передавать соответствующие заголовки согласно контракту; transport сохраняет их при retry, но не выдумывает ключи и версии.
