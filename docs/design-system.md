# Fanap Design System

> A reference for generating new UI that matches Fanap's production look & feel.
> Source of truth: `templates/base.html` (`tailwind.config` + `:root` CSS variables).
> Stack: **Tailwind CSS (CDN)** + **HTMX** + Jinja templates. Dark-mode only.

Fanap is a Fantasy Premier League (FPL) decision tool. The aesthetic is a **dark
"data terminal / broadcast" look**: near-black teal-tinted backgrounds, a single
teal accent, condensed uppercase headings, and dense, card-based stat layouts.
Brand voice is audit-led and accountable — confident, data-first, no fluff.

---

## 1. Design Tokens

### Colors

| Token | Hex | Role |
|---|---|---|
| `primary` | `#22756c` | Brand teal — accent, CTAs, active states |
| `primary-hover` | `#2a8f84` | Hover/lighter teal |
| `primary-dim` | `#1a5c55` | Pressed / gradient end |
| `background-dark` | `#0a0f0e` | App background (near-black) |
| `card-dark` | `#121918` | Card / panel surface |
| `border-dark` | `#1e2a28` | Borders, dividers |
| `text` | `#f0f4f3` | Primary text (use `text-white` in practice) |
| `text-secondary` | `#9ca8a6` | Secondary text |
| `text-muted` | `#6b7a77` | Muted / captions |

**FDR scale** (Fixture Difficulty Rating — semantic, green=easy → red=hard):

| Token | Hex | Meaning |
|---|---|---|
| `fdr-1` / `fdr-2` | `#00ff87` | Easy fixture |
| `fdr-3` | `#e7e7e7` | Neutral |
| `fdr-4` | `#ff1751` | Hard |
| `fdr-5` | `#80072d` | Very hard |

Common opacity utilities in use: `bg-primary/10`, `bg-primary/20`, `border-primary/30`,
`hover:border-primary/50`, `bg-white/5`. Use these for tinted backgrounds and subtle borders.

### Typography

| Family | Tailwind class | Used for |
|---|---|---|
| **Inter** | `font-sans` (default) | Body text, paragraphs, data |
| **Roboto Condensed** | `font-condensed` | Headings, labels, stat captions — **usually `uppercase tracking-wide/wider`** |
| **Space Grotesk** | `font-display` | Display / hero numerals |
| **Material Symbols Outlined** | `.material-symbols-outlined` | Icons (weight 400, optical size 24) |

**Heading recipe (the signature look):**
```html
<h2 class="text-white text-3xl md:text-4xl font-condensed font-bold tracking-tight uppercase">…</h2>
<!-- section label -->
<h3 class="text-white text-lg font-condensed font-bold uppercase tracking-wide mb-4 flex items-center gap-2">…</h3>
<!-- stat caption -->
<span class="text-gray-400 text-xs uppercase tracking-wider mb-1 font-condensed">…</span>
```

### Radii, shadow, motion

| Token | Value |
|---|---|
| `rounded` (DEFAULT) | `0.25rem` |
| `rounded-lg` | `0.5rem` — small cards, inputs, icon buttons |
| `rounded-xl` | `0.75rem` — **primary card radius** |
| `rounded-full` | pills, avatars, progress bars, status dots |
| `shadow-glow` | `0 0 15px rgba(34,117,108,0.15)` — teal glow on emphasis |

Standard interaction: `transition-colors` / `transition-all`, hover lifts border to
`hover:border-primary/30` (or `/50`), icons scale with `group-hover:scale-110`.

### Spacing & layout

- App shell: sidebar `<nav>` + sticky `<header>` (`bg-card-dark/80 backdrop-blur-md border-b border-border-dark`) + scrollable `<main class="p-4 md:p-8">`.
- Content max width: `max-w-[1400px] mx-auto`, vertical rhythm `flex flex-col gap-8`.
- Card padding: `p-4` (compact) · `p-5`/`p-6` (default) · `p-8` (hero/empty states).

---

## 2. Core Components

All recipes are real Tailwind class strings used in production — copy them verbatim.

### Card (the workhorse — used ~100+ times)
```html
<div class="bg-card-dark border border-border-dark rounded-xl p-6 shadow-lg">…</div>
```
Variants:
- Compact: `bg-card-dark border border-border-dark rounded-lg p-4`
- Interactive: add `hover:border-primary/30 transition-all group`
- Centered/empty state: `… rounded-xl p-8 text-center`
- Loading: `… rounded-xl p-6 animate-pulse`

### Button — primary CTA
```html
<button class="flex items-center gap-1.5 px-3 py-1.5 bg-primary text-black rounded-lg
  text-xs font-bold font-condensed uppercase tracking-wide hover:bg-primary/90 transition-colors">
  <span class="material-symbols-outlined text-sm">bolt</span> Action
</button>
```
Note: primary buttons use **`text-black` on teal** (teal is light enough), condensed uppercase.

### Button — icon / ghost
```html
<button class="size-9 bg-card-dark border border-border-dark rounded-lg flex items-center
  justify-center text-gray-500 hover:text-primary hover:border-primary/30 transition-colors">
  <span class="material-symbols-outlined">tune</span>
</button>
```

### Input
```html
<input class="w-full bg-card-dark border border-border-dark rounded-xl py-4 pl-12 pr-12
  text-white focus:ring-1 focus:ring-primary focus:border-primary placeholder:text-gray-600
  font-medium shadow-sm transition-all"/>
```

### Chip / badge
```html
<span class="shrink-0 px-1.5 py-0.5 rounded text-[9px] font-bold bg-primary/20 text-primary
  border border-primary/30 leading-none uppercase">NEW</span>
```

### Stat tile
```html
<div class="bg-card-dark border border-border-dark rounded-xl p-4 text-center
  hover:border-primary/50 transition-colors group">
  <p class="text-gray-400 text-xs uppercase tracking-wider mb-1 font-condensed">xPts</p>
  <p class="text-white text-3xl font-display font-bold">8.4</p>
</div>
```

### Icon medallion (feature/list icon)
```html
<div class="w-10 h-10 bg-primary/10 text-primary rounded-lg flex items-center justify-center
  flex-shrink-0 group-hover:scale-110 transition-transform">
  <span class="material-symbols-outlined">insights</span>
</div>
```

### Avatar
```html
<div class="relative size-16 rounded-full flex items-center justify-center bg-gray-800
  ring-2 ring-card-dark shadow-lg">…</div>
```

### Progress / meter bar
```html
<div class="flex-1 h-2 bg-background-dark rounded-full overflow-hidden">
  <div class="h-full bar-gradient shadow-glow rounded-sm transition-all duration-300" style="width:72%"></div>
</div>
```
`.bar-gradient` = `linear-gradient(90deg, #22756c 0%, #1a5c55 100%)`.

### Live / status dot (pinging)
```html
<span class="relative flex h-2 w-2">
  <span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-primary opacity-75"></span>
  <span class="relative inline-flex rounded-full h-2 w-2 bg-primary"></span>
</span>
```

---

## 3. Notes for generating new designs

- **Dark-only.** Background `#0a0f0e`, surfaces `#121918`, never assume light mode.
- **One accent.** Teal `#22756c` is the only brand color — don't introduce new hues
  except the FDR semantic scale for difficulty data.
- **Headings are condensed + uppercase**; body is Inter; big numbers are Space Grotesk.
- **Cards over chrome.** Group content into bordered cards (`rounded-xl`, `border-border-dark`),
  hover-lift the border to teal for anything clickable.
- **Icons** are Material Symbols Outlined, not emoji or SVG sets.
- **Voice:** audit-led, accountable, data-first. Labels are terse and uppercase
  ("XPTS", "FORM", "PRICE RISK"), not chatty.
