import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from '@/app/App';
import { loadConfig } from '@/shared/config/config';
import './shared/styles/global.css';
import './shared/styles/catalog.css';
import './shared/styles/events.css';
import './shared/styles/seller.css';
import './shared/styles/recommendations.css';
import './shared/styles/inquiries.css';

async function bootstrap() {
  const element = document.getElementById('root');
  if (!element) throw new Error('Application root is missing');
  const root = createRoot(element);
  root.render(
    <main className="screen-message" role="status">
      Загрузка EventKit…
    </main>,
  );
  try {
    const config = await loadConfig();
    root.render(
      <StrictMode>
        <App config={config} />
      </StrictMode>,
    );
  } catch {
    root.render(
      <main className="screen-message" role="alert">
        <h1>Не удалось запустить EventKit</h1>
        <p>Проверьте публичную конфигурацию приложения и перезагрузите страницу.</p>
        <button type="button" onClick={() => window.location.reload()}>
          Повторить
        </button>
      </main>,
    );
  }
}

void bootstrap();
