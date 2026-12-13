import { MAX_OFFSET, PAGE_SIZE } from '../utils/filters';

export function Pagination({
  total,
  offset,
  change,
}: {
  total: number;
  offset: number;
  change: (offset: number) => void;
}) {
  if (total <= PAGE_SIZE && offset === 0) return null;
  const last = Math.min(
    Math.max(0, Math.ceil(total / PAGE_SIZE) - 1),
    Math.floor(MAX_OFFSET / PAGE_SIZE),
  );
  const page = Math.floor(offset / PAGE_SIZE);
  return (
    <nav className="catalog-pagination" aria-label="Страницы каталога">
      <button
        className="button--secondary"
        type="button"
        disabled={offset === 0}
        onClick={() => change(Math.max(0, offset - PAGE_SIZE))}
      >
        ← Назад
      </button>
      <span>
        Страница {page + 1} из {Math.max(last + 1, page + 1)}
      </span>
      <button
        className="button--secondary"
        type="button"
        disabled={page >= last}
        onClick={() => change(offset + PAGE_SIZE)}
      >
        Далее →
      </button>
    </nav>
  );
}
