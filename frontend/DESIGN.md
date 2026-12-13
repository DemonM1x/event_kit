# EventKit — F2 design system

## Visual direction

Minimalist warm light interface, dark contrast surfaces, terracotta actions, sand highlights. Brand mark: four-point spark from the supplied palette reference. System font stack with Cyrillic support; no remote fonts, image services or CDN.

## Tokens

All colors, radii, shadow and motion constants live in `src/shared/styles/tokens.css`.

| Token               | Value      | Use                                   |
| ------------------- | ---------- | ------------------------------------- |
| `--ink`             | `#050517`  | Text, dark panels                     |
| `--terracotta`      | `#CF5C36`  | Brand and primary actions (dark text) |
| `--sand`            | `#EFC88B`  | Highlight, buttons on dark panels     |
| `--canvas`          | `#FAF8F3`  | Page background                       |
| `--surface`         | `#FFFDFA`  | Cards and form surfaces               |
| `--accent`          | `#A63E20`  | Accessible text accent and focus      |
| `--radius-sm/md/lg` | 10/18/28px | Controls, cards, sections             |

Main color-pair contrast ratios: ink/terracotta 5.03:1, ink/sand 12.79:1, accent/canvas 5.94:1. Use the darker semantic accent for small text rather than raw terracotta on cream.

## Reusable UI

- `Brand`: home link and spark symbol.
- `Icon`: small SVG library; decorative icons are hidden from assistive technology.
- `ButtonLink`: typed React Router link with primary, secondary and light variants. Use native buttons for actions and links for navigation.
- `AuthShell`: consistent login, registration and profile layout, decorative brand panel on desktop.
- Shared CSS classes: `.button`, `.step-card`, `.eyebrow`, `.tag`, `.notice`, `.field-error`, `.auth-form`, `.section-heading`, `.step-grid`.
- Existing auth labels, validation, disabled submit states and keyboard controls are preserved.

## Responsive layout and motion

Desktop hero and auth shell use two columns. At <=900px the hero becomes single-column, at <=650px cards and auth layout become single-column and navigation wraps. No fixed-width content or forced horizontal scrolling. Route enter animation: 420ms; controls and card hover: 200ms; decorative drift runs once forward and back over 4s. `prefers-reduced-motion` disables motion and smooth scrolling. No animation library needed.

## Implementation boundaries

F2 is a presentation layer. The example kit is explicitly marked as a concept; dashboard modules marked 'Скоро' are noninteractive until the related F3–F7 feature is implemented. The partner CTA preselects the seller registration role; role validation and actual assignment are unchanged. Existing F1 session fixes are preserved: `session.ts` is not overwritten, and the known LoginPage destination narrowing is included. API, generated DTOs, dependency files, backend, infrastructure and secrets are untouched.

## Checks

Static TS/TSX syntax and CSS parsing passed. A static browser render of the real presentation components with stubbed auth/router hooks was checked at 280, 390, 768 and 1440px for home/login: no horizontal overflow, reduced motion disabled animations, expected accessible heading names present. These are not end-to-end React or backend tests. `tests/e2e/design.spec.ts` adds responsive/reduced-motion and partner registration checks for the real app. Run the normal lint, Vitest, typecheck/build and Playwright locally; npm registry is unavailable in the preparation environment. See `INSTALL-F2.md`.
