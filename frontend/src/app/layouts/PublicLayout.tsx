import { Link, Outlet } from 'react-router';

export function PublicLayout() {
  return (
    <>
      <a className="skip-link" href="#main">
        К содержанию
      </a>
      <header className="site-header">
        <div className="container header-content">
          <Link className="brand" to="/">
            EventKit<span>.</span>
          </Link>
          <nav aria-label="Основная навигация">
            <Link to="/">Главная</Link>
          </nav>
        </div>
      </header>
      <main id="main" className="container main-content" tabIndex={-1}>
        <Outlet />
      </main>
      <footer className="container site-footer">EventKit · среда разработки</footer>
    </>
  );
}
