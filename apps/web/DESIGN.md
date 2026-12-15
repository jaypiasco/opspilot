# OpsPilot Design System — Warm Minimalism & Organic Technical UI

## Brand & Style
OpsPilot's Control Plane pairs **Warm Minimalism** with **Organic Technical UI**:
- **Editorial restraint:** Warm alabaster parchment (`#FAF8F5`) and warm stone (`#F3EFE8`) surfaces, paired with refined editorial serif display headings (`Newsreader`).
- **Strictly flat architecture:** Zero drop shadows anywhere (`shadow-none`). Hierarchy is communicated solely through tonal surface shifts and crisp `1px` hairline borders (`#E4DFD5`).
- **Technical precision:** `Inter` with `tabular-nums` for operational data and metrics, plus uppercase, wide-tracked `JetBrains Mono` micro-labels (`0.12em` tracking) for KPI card headers, chart headers, table column headers, and status tags.

## Color Tokens
- **Canvas (`--background`):** `#FAF8F5`
- **Surface / Card (`--card`):** `#FBF9F6`
- **Recessed Surface / Sidebar (`--secondary`, `--sidebar`):** `#F3EFE8`
- **Primary Ink (`--foreground`):** `#1C1B18`
- **Muted Umber (`--muted-foreground`):** `#6E6A61`
- **Hairline Border (`--border`):** `#E4DFD5`
- **Primary Botanical Sage (`--primary`):** `#2B5B45`
- **Pending / Warning Amber:** `#B45309`
- **Destructive Mineral Crimson (`--destructive`):** `#BA1A1A`

## Typography
- **Display / Headings (`font-serif`):** `Newsreader`
- **UI Body & Metrics (`font-sans`):** `Inter` (`font-variant-numeric: tabular-nums` on all numeric data)
- **Micro-Labels & Telemetry (`font-mono`):** `JetBrains Mono` (uppercase, `tracking-[0.12em]`, `10px–11px`)

## Elevation
- **Zero drop shadows.** No `box-shadow` on cards, buttons, modals, dropdowns, or navigation rails.
