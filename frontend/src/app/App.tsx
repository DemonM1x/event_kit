import { BrowserRouter } from 'react-router';
import { AppProviders } from './providers';
import { AppRoutes } from './router';
import { ErrorBoundary } from '@/shared/ui/ErrorBoundary';
import type { AppConfig } from '@/shared/config/config';

export function App({ config }: { config: AppConfig }) {
  return (
    <ErrorBoundary>
      <AppProviders config={config}>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AppProviders>
    </ErrorBoundary>
  );
}
