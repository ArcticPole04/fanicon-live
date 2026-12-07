# Design System: Fanicon Archive — Media Gallery Edition

## 1. Visual Theme & Atmosphere
A curated, darkroom-inspired **Media Gallery** desktop workspace for personal fanclub media archiving, live stream recording, and offline browsing. The interface is calm, restrained, and content-first — letting archived photos, video frames, and live stream thumbnails take visual center stage while controls recede into quiet tonal layers.

- **Density:** Daily App Balanced (5/10) — generous breathing room around media grids and preview panes, with compact, scannable metadata and status indicators.
- **Variance:** Refined Editorial Grid (5/10) — clean left control rail paired with a wide gallery canvas, split preview inspector, and collapsible bottom activity log drawer.
- **Atmosphere:** Like a modern photo darkroom or museum archive app (inspired by Apple Photos, Eagle, and Lightroom's darkroom restraint) — crisp 1px hairlines, subtle surface elevation, zero neon glows, zero visual clutter.

## 2. Color Palette & Roles

### Dark Mode (Primary — Gallery Darkroom)
- **Obsidian Canvas** (`#0F1115`) — Primary application window background and deepest backdrop (never pure `#000000`).
- **Slate Rail** (`#14171D`) — Left sidebar surface housing brand identity, account badge, core sync actions, and archive metrics.
- **Graphite Stage** (`#191D24`) — Main workspace backdrop, tab pane surface, and media grid canvas.
- **Elevated Gallery Card** (`#20252E`) — Content cards, settings groups, stat tiles, media item frames, and input fields.
- **Interactive Slate** (`#282E3A`) — Hover states for media cards, table rows, ghost buttons, and secondary controls.
- **Hairline Border** (`#2B313E`) — 1px structural borders, card outlines, and subtle horizontal dividers.
- **Alabaster Ink** (`#F1F3F6`) — Primary headings, active navigation labels, media titles, and high-contrast values.
- **Cool Pewter** (`#9AA3B2`) — Secondary text, timestamps, file sizes, community labels, and inactive tabs.
- **Muted Ash** (`#667085`) — Disabled controls, placeholder text, and low-priority metadata.
- **Muted Cobalt Mist** (`#5B8DEF`) — Single calibrated primary accent (saturation < 80%) for primary CTAs, active tab underlines, focus rings, and selected media outlines. Hover: `#729DF2`, soft tint: `rgba(91, 141, 239, 0.14)`.

### Light Mode (Secondary — Daylight Gallery Paper)
- **Gallery Paper** (`#F6F7F9`) — Primary application window background.
- **Alabaster Rail** (`#EFEFF2`) — Left sidebar surface with quiet tonal separation.
- **Exhibition Surface** (`#FFFFFF`) — Elevated cards, media frames, tables, and form inputs.
- **Soft Mist Hover** (`#E9ECF1`) — Hover state for rows, cards, and secondary buttons.
- **Whisper Hairline** (`#E2E5EC`) — 1px structural borders and dividers.
- **Charcoal Ink** (`#181A1F`) — Primary headings and body text.
- **Slate Secondary** (`#5A6373`) — Metadata, timestamps, and descriptive hints.
- **Silver Muted** (`#8F98A8`) — Disabled states and placeholders.
- **Editorial Cobalt** (`#2F66D0`) — Primary accent for CTAs, active selections, and focus rings. Hover: `#2554B0`, soft tint: `rgba(47, 102, 208, 0.10)`.

### Semantic Status Colors (Restrained)
- **Live / Recording Coral:** Dark `#E56B6F` (tint `rgba(229, 107, 111, 0.16)`) | Light `#C84349` (tint `#FDECEC`) — Active live streams, recording badges, stop/danger actions.
- **Synced / Success Sage:** Dark `#49B675` (tint `rgba(73, 182, 117, 0.15)`) | Light `#23854E` (tint `#EAF7F0`) — Incremental sync CTA, completed downloads, healthy checks.
- **Warning Amber:** Dark `#E0A44B` (tint `rgba(224, 164, 75, 0.15)`) | Light `#B87A14` (tint `#FDF5E6`) — Skipped items, session expiring, partial recordings.
- **Error Rose:** Dark `#E26D6D` | Light `#C43E3E` — Failed downloads, API errors.

## 3. Typography Rules
- **Display & UI Sans:** `Satoshi` / `Plus Jakarta Sans` (Desktop Windows Qt stack: `"Segoe UI Variable Display", "Segoe UI Variable Text", "Microsoft YaHei UI", "PingFang SC", sans-serif`).
- **Monospace (Metrics, File Sizes, Timestamps, Logs):** `JetBrains Mono` (Desktop Windows Qt stack: `"Cascadia Mono", "Consolas", monospace`).
- **Hierarchy:**
  - **Brand Title:** 17px, Semibold (600), tight tracking (`-0.02em`).
  - **Page Title:** 20px, Semibold (600), Alabaster Ink / Charcoal Ink.
  - **Section Title:** 14px, Semibold (600), clean spacing above content blocks.
  - **Body & Controls:** 13px, Regular (400), comfortable line height (`1.5`).
  - **Captions & Metadata:** 12px, Regular (400), Cool Pewter / Slate Secondary.
  - **Numeric Stats & Badges:** 12px–13px, Medium (500), Monospace / tabular numerals.
- **Banned:** `Inter`, generic serif fonts (`Times New Roman`, `Georgia`), oversized screaming headlines.

## 4. Component Stylings
- **Left Control Rail (256px):** Quiet tonal sidebar with brand header, compact account status card (avatar dot + username + session status), stacked action buttons (Primary Accent for Login/Refresh, Success Sage tint for Incremental Sync, Neutral for Full Sync, Danger tint for Stop), a 2x4 monospace archive stat grid inside an elevated card, and bottom ghost links for Media Folder / Tool Folder.
- **Top Workspace Header & Navigation:** Clean horizontal header with page title, subtle subtitle, and segmented Dark/Light theme pill toggle. Modern tab bar with generous padding, subtle hover fill, and a crisp 2px bottom accent indicator for the active tab (`同步`, `最近同步`, `直播录制`, `归档与导出`, `账号登录`, `设置`, `关于`).
- **Media Gallery Cards (Primary Showcase):** Generously rounded thumbnails (`10px` radius) framed inside elevated cards (`12px` radius) with 1px hairline borders. Each media card displays a clean aspect-ratio thumbnail with a subtle media-type badge (e.g., `VIDEO`, `LIVE`, `IMG`), filename/caption below, and muted timestamp + file size. Hover elevates border to accent tint; selected state shows a crisp 1.5px Cobalt outline and soft accent fill.
- **Split Media Inspector & Lightbox:** Right-side preview drawer shows a large crisp preview image/video frame, metadata key-value rows (source, community, date, size, status), and quick action buttons (Open Lightbox, Reveal in Explorer, Open File). The Lightbox opens in a deep obsidian darkroom (`#0B0D11`) with minimal floating toolbar controls (zoom %, fit, 1:1, prev/next, reveal).
- **Buttons:** Flat, tactile, `8px` radius (`14px` pill radius for filter chips and compact toggles). No outer neon glows. Clear visual hierarchy: Solid Accent Primary, Tinted Semantic (Success/Danger), Subtle Elevated Secondary, Transparent Ghost.
- **Inputs, Combos & Search Bars:** `8px` radius, `34px` comfortable height, hairline border that transitions cleanly to the Accent color on focus.
- **Tables & Lists:** Clean alternating subtle rows, `38px` row height, crisp header bar with muted uppercase/medium labels, soft accent-tinted selection row.
- **Bottom Collapsible Activity Log:** Sleek dark terminal drawer (`#0D0F13` in both themes) with a minimal header bar (status title + Collapse/Clear pill buttons) and monospace colored log lines.
- **Scrollbars:** Ultra-slim (`7px`), borderless track, rounded pill thumb that brightens subtly on hover.

## 5. Layout Principles
- **Two-Column Desktop Shell:** Fixed 256px left control rail + flexible main gallery workspace (`min-width: 1000px`, default `1240x820`).
- **Generous Whitespace:** `20px` outer workspace padding, `16px` card internal padding, `12px–14px` grid gaps between media cards.
- **Clean Spatial Separation:** Zero overlapping text on thumbnails except tiny corner format badges; clear visual separation between filter bar, media grid, inspector panel, and collapsible log drawer.

## 6. Anti-Patterns (Strictly Banned)
- No pure black (`#000000`) backgrounds.
- No AI purple/blue neon glows, harsh gradients, or glassmorphism clutter.
- No emojis in UI chrome or buttons.
- No `Inter` font or serif fonts.
- No fabricated metrics or fake dashboard KPI blocks.
- No cramped 1px-gap grids or harsh high-contrast borders.
