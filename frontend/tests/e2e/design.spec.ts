import { expect, test } from '@playwright/test';

test('F2: home is responsive and respects reduced motion', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  await expect(
    page.getByRole('heading', { name: 'Соберите мероприятие в одном месте' }),
  ).toBeVisible();
  await expect(page.locator('.page-enter')).toHaveCSS('animation-name', 'none');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.getByRole('link', { name: 'Как это работает' }).click();
  await expect(page).toHaveURL(/#how-it-works$/);
  await expect(page.getByRole('heading', { name: 'От идеи до мероприятия.' })).toBeInViewport();
});

test('F2: partner CTA opens registration with seller selected', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('link', { name: 'Стать партнёром' }).click();
  await expect(page).toHaveURL(/\/register\?role=seller$/);
  await expect(page.getByLabel('Тип аккаунта')).toHaveValue('seller');
});
