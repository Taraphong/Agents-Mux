---
name: frontend-ui
description: "Build or refine the chat/pairing UI with plain ES modules and CSS, preserving accessibility, themes, and bilingual text. Use when changing templates, styles, layout, components, icons, or responsive behavior; triggers include frontend, UI, CSS, responsive, หน้าเว็บ, ปรับแต่งหน้าตา. Follows the no-bundler module structure."
---

# Frontend / UI

Use this skill for UI changes in the plain HTML/CSS/JS frontend. Match existing
component patterns and keep both languages and themes working.

## Step-by-Step Workflow

1. Locate the right files: feature logic under `templates/index/modules/`, markup
   partials under `templates/index/partials/`, styles under
   `templates/index/styles/` or `index.css`, and pairing files under
   `templates/pair/`. Check whether the changed JS module is listed in
   `tsconfig.json`.
2. Read the current markup, CSS, translations, and event wiring before editing.
   Reuse existing components, icons, utility classes, and state helpers.
3. Implement the smallest accessible interaction:
   - semantic controls with visible labels or `aria-label`;
   - keyboard focus and activation work, dialogs keep focus/labels;
   - theme variables rather than hardcoded one-theme colors;
   - responsive behavior at mobile, tablet, and desktop widths.
4. Add all user-visible strings to both `I18N.en` and `I18N.th` (or `STRINGS` in
   `templates/pair/pair.js`); use `data-i18n*` in HTML and `t(...)` in JS. Do not
   leave one language missing.
5. Keep CSS braces balanced, avoid layout overflow, and verify reduced-motion or
   loading/error states where relevant. Update the module import/version query
   only if the project's existing cache-busting pattern requires it.
6. Run the focused checks: `node --test`, `node scripts/checks/check_i18n.mjs`,
   `python3 scripts/checks/check_css_braces.py`,
   `python3 scripts/checks/check_accessibility.py`, and `npm run typecheck` when
   JS types changed. Then run the full gate when practical.
7. If testing on Termux, use the deployed URL from `start_web.sh --check`, not
   the local development server, and test both light/dark themes and a narrow
   viewport.

## Guidelines / Rules

- Do not introduce a bundler, framework, or build step; use plain ES modules.
- Preserve existing user work and avoid unrelated visual redesigns.
- Prefer in-page notices, dialogs, and status messages over browser alert/prompt.
- Do not return or render secrets from settings; keep masked placeholders intact.
- Use inline SVG icons consistent with existing navigation/control sets rather
  than emoji or font glyphs.
- Keep JS formatted with the project formatter and typed files in `tsconfig.json`.

## Examples

Request: `เพิ่มปุ่มคัดลอกข้อความใน bubble`

Result: add an accessible icon button with `aria-label` and tooltip, wire click
to copy with success/failure notice, add Thai and English keys, style it with
theme variables, and run i18n, accessibility, CSS brace, JS tests, and typecheck.

## Gotchas / Edge Cases

- A CSS rule that looks fine in one theme can fail contrast in the other; check
  both themes and focus states.
- Dynamic text injected with `innerHTML` can break escaping or translation
  lookup; prefer `textContent` and `t(...)`.
- Long Thai strings and narrow screens cause wrapping/overflow; test at mobile.
- Interactive elements must be real buttons/links, not click-only divs.
