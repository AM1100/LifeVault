# LifeVault v0.1.0 — UI Design System (Linear-Inspired)

## 1. Design Philosophy
Minimalist, compact, keyboard-first, information-dense, quiet & refined. Inspired by Linear's visual hierarchy and interaction polish (without copying Linear's branding or assets).

## 2. Design Tokens (`frontend/src/styles/tokens.css`)
All colors, surfaces, borders, radii, spacing, and transitions are defined as CSS custom properties under `:root` (Light) and `[data-theme="dark"]` (Dark, default). Components MUST reference tokens rather than hardcoded hex values.

### Dark Theme (Default)
- `--bg-canvas`: `#0D0E11`
- `--bg-sidebar`: `#111216`
- `--bg-surface`: `#16181D`
- `--bg-surface-hover`: `#1D2026`
- `--bg-surface-active`: `#242832`
- `--border-subtle`: `rgba(255, 255, 255, 0.07)`
- `--border-strong`: `rgba(255, 255, 255, 0.14)`
- `--text-primary`: `#ECEEF2`
- `--text-secondary`: `#9BA1AE`
- `--text-muted`: `#6B7280`
- `--accent`: `#38B2AC` (low-saturation teal)
- `--accent-hover`: `#4FD1C5`
- `--accent-subtle`: `rgba(56, 178, 172, 0.14)`
- `--danger`: `#E56B6F`
- `--warning`: `#E2A93B`
- `--success`: `#34C77B`

### Light Theme
- `--bg-canvas`: `#F7F8FA`
- `--bg-sidebar`: `#F1F3F6`
- `--bg-surface`: `#FFFFFF`
- `--bg-surface-hover`: `#F2F4F8`
- `--bg-surface-active`: `#E8ECF2`
- `--border-subtle`: `rgba(15, 23, 42, 0.08)`
- `--border-strong`: `rgba(15, 23, 42, 0.16)`
- `--text-primary`: `#111827`
- `--text-secondary`: `#4B5563`
- `--text-muted`: `#8A94A6`
- `--accent`: `#0F9D96`
- `--accent-hover`: `#0D857F`
- `--accent-subtle`: `rgba(15, 157, 150, 0.10)`

## 3. Typography & Spacing
- Font stack: `'Inter', -apple-system, BlinkMacSystemFont, 'Noto Sans SC', 'PingFang SC', 'Microsoft YaHei', sans-serif`
- Monospace stack: `'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace`
- Compact scale: page title `16px–18px` (`font-weight: 600`), body `13px–14px`, metadata `12px`, badges `11px`.
- Sidebar width: `236px` expanded, `56px` collapsed.

## 4. Keyboard-First Shortcuts
- `Ctrl+K` / `Cmd+K`: Open Global Command & Search Palette (`CommandMenu`).
- `/`: Focus search input (when not typing in an input/textarea).
- `Esc`: Close modal/drawer/palette or clear active search focus.
- `↑` / `↓` + `Enter`: Navigate and select command palette items or asset list rows.

## 5. Core Views
1. **Login**: Minimal centered card with username/password & clear error feedback.
2. **Home**: Compact 4-metric strip + Recent Added, Recent Accessed, Recent Index Jobs, Category Distribution.
3. **Search**: Prominent search bar, filter chips (category, tag, source), highlighted snippets, matched PDF page badge.
4. **Assets**: Compact Linear-style table (default) + Image Grid toggle, sorting, multi-select batch tagging, slide-over Preview Drawer / Detail page.
5. **Asset Detail / Preview**: Inline Image, PDF (`<iframe>` / object), XSS-safe Markdown, TXT, syntax-highlighted Code, EXIF/metadata sidebar, Tag editor, Download button.
6. **Tags**: Create/rename/recolor/delete tags with asset counts and click-to-filter.
7. **Index Jobs**: Live status polling, progress bar, error details, retry/cancel actions.
8. **Settings**: Data sources management (add/enable/disable/scan/remove), Theme switcher (Dark/Light), Password change, System info.

## 6. Motion
Fast, restrained transitions (`120ms–180ms ease-out`), honoring `@media (prefers-reduced-motion: reduce)`.
