export function HomePage() {
  return (
    <section className="hero" aria-labelledby="home-title">
      <p className="eyebrow">Платформа организации мероприятий</p>
      <h1 id="home-title">Соберите мероприятие в одном месте</h1>
      <p className="intro">
        Площадки, товары и услуги для вашего события. EventKit поможет подобрать совместимые
        предложения.
      </p>
      <div className="notice" role="status">
        <strong>Каркас приложения готов к дальнейшей разработке.</strong>
        <p>Авторизация, каталог и конструктор мероприятий будут подключены на следующих этапах.</p>
      </div>
    </section>
  );
}
