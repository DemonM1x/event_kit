import { fileURLToPath, URL } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, type ProxyOptions } from 'vite';

function proxyRules(): Record<string, ProxyOptions> {
  const raw = process.env.FRONTEND_PROXY_TARGET;
  if (!raw) throw new Error('Set FRONTEND_PROXY_TARGET in the Vite server environment');
  let target: URL;
  try {
    target = new URL(raw);
  } catch {
    throw new Error('Invalid FRONTEND_PROXY_TARGET');
  }
  if (
    !['http:', 'https:'].includes(target.protocol) ||
    target.username ||
    target.password ||
    target.pathname !== '/' ||
    target.search ||
    target.hash
  ) {
    throw new Error('FRONTEND_PROXY_TARGET must be an HTTP(S) origin');
  }
  return {
    '^/api(?:/|$)': { target: target.origin, changeOrigin: false },
    '^/health(?:/|$)': { target: target.origin, changeOrigin: false },
  };
}

export default defineConfig(({ command }) => {
  const proxy = command === 'serve' ? proxyRules() : undefined;
  return {
    plugins: [react()],
    resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
    server: { host: '0.0.0.0', port: 5173, strictPort: true, proxy },
    preview: { host: '0.0.0.0', port: 5173, strictPort: true, proxy },
  };
});
