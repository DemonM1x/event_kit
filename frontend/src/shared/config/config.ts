import { z } from 'zod';

const configSchema = z.strictObject({ api_base_url: z.literal('/api/v1') });
export type AppConfig = Readonly<z.infer<typeof configSchema>>;

export function parseConfig(value: unknown): AppConfig {
  return Object.freeze(configSchema.parse(value));
}

export async function loadConfig(): Promise<AppConfig> {
  const response = await fetch(new URL('/config.json', window.location.origin), {
    cache: 'no-store',
    credentials: 'same-origin',
  });
  if (!response.ok) throw new Error('Не удалось загрузить конфигурацию приложения');
  const value: unknown = await response.json();
  return parseConfig(value);
}
