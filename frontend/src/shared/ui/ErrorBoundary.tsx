import { Component, type PropsWithChildren } from 'react';

type State = { failed: boolean };

export class ErrorBoundary extends Component<PropsWithChildren, State> {
  state: State = { failed: false };

  static getDerivedStateFromError(): State {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return (
        <main className="screen-message" role="alert">
          <h1>Не удалось отобразить страницу</h1>
          <p>Попробуйте перезагрузить приложение.</p>
          <button type="button" onClick={() => window.location.reload()}>
            Перезагрузить
          </button>
        </main>
      );
    }
    return this.props.children;
  }
}
