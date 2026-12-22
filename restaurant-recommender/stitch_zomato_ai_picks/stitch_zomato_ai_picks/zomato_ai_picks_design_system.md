---
name: "Zomato AI Picks"
description: "Dark-mode, precision food-discovery design system for AI-powered restaurant recommendations in Bangalore."
---

## Overview

Zomato AI Picks blends the appetite-forward energy of Zomato with the crisp, low-glare precision of Linear's dark interface. Designed for Bangalore diners deciding where to eat, the system pairs deep obsidian surfaces with focused crimson actions, warm amber rating highlights, and semantic emerald badges. Every card, filter control, and AI rationale is structured for rapid scanning and zero visual clutter, with no light-theme surfaces anywhere.

## Colors

The palette is strictly dark-mode. Near-black `#0E0F13` forms the canvas ground, `#171A21` defines primary cards with a `1px` `#262A33` hairline border, and `#1E222B` elevates interactive controls, dropdowns, and highlighted AI blocks.

- **Primary (`#E23744`):** Zomato-inspired crimson for primary buttons, active segmented controls, and rank badges.
- **Secondary (`#F5A524`):** Warm amber for star ratings, highlight accents, and relaxed-filter notices.
- **Success (`#2FBF71`):** Emerald green reserved exclusively for "Online order" and "Table booking" availability badges.
- **Error (`#FF5449`):** High-contrast coral red for validation messages and error states.

```yaml
colors:
  background: "#0E0F13"
  on-background: "#F2F4F8"
  surface: "#171A21"
  on-surface: "#F2F4F8"
  surface-elevated: "#1E222B"
  on-surface-elevated: "#F2F4F8"
  on-surface-variant: "#9AA3B2"
  muted: "#6B7385"
  outline: "#262A33"
  primary: "#E23744"
  on-primary: "#0D0D0D"
  primary-container: "#410007"
  on-primary-container: "#FFDAD8"
  secondary: "#F5A524"
  on-secondary: "#2A1800"
  secondary-container: "#462B00"
  on-secondary-container: "#FFDDB5"
  success: "#2FBF71"
  on-success: "#00210E"
  success-container: "#0B2E1B"
  on-success-container: "#7CF0AB"
  error: "#FF5449"
  on-error: "#410002"
  error-container: "#690005"
  on-error-container: "#FFDAD6"
```

## Typography

Headings use **Poppins** for geometric warmth and clear visual hierarchy, while **Inter** handles all body copy, form controls, numeric figures, and micro-labels with crisp legibility at small sizes. Numeric prices, ratings, and counts use `tabular-nums`.

```yaml
typography:
  display-lg:
    fontFamily: "Poppins"
    fontSize: 36px
    fontWeight: 700
    lineHeight: 44px
    letterSpacing: -0.5px
  display-lg-mobile:
    fontFamily: "Poppins"
    fontSize: 28px
    fontWeight: 700
    lineHeight: 36px
    letterSpacing: -0.25px
  headline-lg:
    fontFamily: "Poppins"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 32px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "Poppins"
    fontWeight: 600
    fontSize: 20px
    lineHeight: 28px
    letterSpacing: -0.15px
  title-lg:
    fontFamily: "Poppins"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: 0px
  title-md:
    fontFamily: "Inter"
    fontSize: 16px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: 0px
  body-lg:
    fontFamily: "Inter"
    fontSize: 15px
    fontWeight: 400
    lineHeight: 22px
    letterSpacing: 0px
  body-md:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  label-md:
    fontFamily: "Inter"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0.2px
  label-sm:
    fontFamily: "Inter"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0.3px
```

## Layout & Spacing

A strict **8px** grid (with a `4px` half-step for tight badge and icon spacing) governs all padding, gaps, and component dimensions.

- **Desktop (1440px):** Top navbar (`64px` height) spans full width. Below it, a centered `max-w-[1376px]` two-column workspace places a sticky `320px` left sidebar ("Your Preferences") beside a fluid main content column separated by a `32px` gutter.
- **Mobile (390px):** Single-column stacked layout with `16px` horizontal page margins. The sidebar collapses into a compact "Preferences" bar / bottom sheet triggered by a sticky "Filters" button, while the primary CTA remains sticky at the bottom.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 48px
  page-margin: 24px
```

## Elevation & Depth

Depth is achieved through tonal stepping (`#0E0F13` → `#171A21` → `#1E222B`) paired with crisp `1px` `#262A33` borders rather than heavy drop shadows. Interactive cards lift subtly (`-translate-y-0.5`) on hover with a soft crimson glow (`0 8px 28px -8px rgba(226, 55, 68, 0.22)`), and focused inputs display a `2px` crimson ring. The `#1` Top Pick card receives a crimson-tinted border and subtle ambient glow to anchor the recommendation list.

## Shapes

Cards use generous `16px` (`lg`) corners to feel approachable and modern, while form inputs, textareas, and segmented controls use `10px` (`DEFAULT`) corners for crisp structure. Chips, status pills, and rank badges use `full` (`9999px`) pill geometry.

```yaml
rounded:
  sm: 6px
  DEFAULT: 10px
  md: 12px
  lg: 16px
  xl: 20px
  full: 9999px
```

## Motion & Micro-interaction

Motion is snappy and tactile. Button press states scale down slightly (`active:scale-[0.98]`), card hover lifts land in `180ms`, and loading skeletons pulse with a smooth horizontal dark shimmer. All transitions animate only `transform`, `opacity`, and `color` and respect `prefers-reduced-motion`.

```yaml
motion:
  state-change:
    duration: 150ms
    delay: 0ms
    timingFunction: ease-out
  card-lift:
    duration: 180ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  surface-enter:
    duration: 250ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

- **Tone:** Warm, local-savvy, and concise—like a knowledgeable Bangalore foodie friend.
- **Capitalisation:** Sentence case for all headings, labels, buttons, and notices (except proper nouns like Bangalore neighborhoods and restaurant names).
- **Formatting:** Always use the `₹` symbol for pricing (`₹800 for two`), `★` or amber star icon with one decimal place for ratings (`4.4`), and localized vote counts (`1,840+ votes`).
- **States:** Empty states invite craving discovery ("Tell us what you're craving"); loading states reassure ("Finding your perfect table…"); error and no-result states always pair a clear explanation with an immediate recovery action.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Banner** → `@components/banner.html` — `banner-info`, `banner-with-action`, `banner-dismissible`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Chip** → `@components/chip.html` — `chip-action`, `chip-input`, `chip-with-icon`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
