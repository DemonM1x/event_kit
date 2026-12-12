import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';
import { AppRoutes } from '@/app/router';

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

describe('public routing', () => {
  it('renders the home page', () => {
    renderAt('/');
    expect(
      screen.getByRole('heading', { name: 'Соберите мероприятие в одном месте' }),
    ).toBeVisible();
  });
  it('renders a 404 and permits navigation back to home', async () => {
    renderAt('/missing');
    expect(screen.getByRole('heading', { name: 'Страница не найдена' })).toBeVisible();
    await userEvent.setup().click(screen.getByRole('link', { name: 'На главную' }));
    expect(
      screen.getByRole('heading', { name: 'Соберите мероприятие в одном месте' }),
    ).toBeVisible();
  });
});
