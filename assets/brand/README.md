<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="sluice-fullmark-reverse.svg">
    <img src="sluice-fullmark.svg" alt="Sluice" width="220">
  </picture>
</p>

# Brand

One arch. One dropping stream. One halftone dot.

Sluice filters the open web down to clean, local, usable knowledge. The mark is
that sentence at its smallest: a round-topped arch — the colonnade of the
supplied print, an aqueduct, a sluice gate — with a single halftone dot set in
the opening above a clean stream falling through to the baseline. The arch is
structure; the dot is the print screen that made the plate; the pill is the
output: Markdown, JSON, a ranked chunk. It is drawn from the machinery of the
product, not a letter in a tile.

The wordmark sets **sluice** in Bricolage Grotesque ExtraBold (optical size 96,
width 100, weight 800, tracking −0.02 em), converted to outlines. Bricolage's
warm, chunky lowercase sits beside the machined arch without echoing it; the
heavy stems and round bowls read like a product rather than a badge. In the
fullmark the mark is scaled to the cap height of the wordmark, so the arch's
baseline is the letters' baseline.

![Sluice brand sheet: fullmark, mark sizes, favicon plate, type specimen, and palette](brand-sheet.jpg)

## Assets

| File | Use |
| --- | --- |
| `sluice-fullmark.svg` / `sluice-fullmark-reverse.svg` | Mark and wordmark in Crimson or Bone, for light or dark and photographic backgrounds. ViewBox `0 0 491.1 110`. |
| `sluice-mark.svg` / `sluice-mark-reverse.svg` | The arch alone, for square placements. ViewBox `0 0 64 64`. |
| `sluice-wordmark.svg` / `sluice-wordmark-reverse.svg` | Outlined lowercase wordmark alone. ViewBox `0 0 341.85 101.15`. |
| `favicon.svg` | Crimson plate with a Bone mark, 64-unit grid with a 14-unit corner radius. |
| `favicon.ico` / `favicon-180.png` | Raster favicon set: ICO contains 16, 32, 48 and 64 px; PNG is the 180 px touch preview. |
| `avatar.svg` / `avatar.png` | 512-unit and 1024 px GitHub/social avatar: full-bleed Crimson, Bone mark. |
| `apple-touch-icon.png` | 180 px touch icon, full-bleed Crimson, Bone mark. |
| `halftone.jpg` | Supplied 2000 × 1125 crimson halftone plate; background for banners, panels and the landing page. |
| `readme-banner.jpg` | 1600 × 900 README banner: reverse fullmark, eyebrow, tagline and meta on the halftone field. |
| `social-preview.jpg` | 1200 × 630 social preview card. |
| `brand-sheet.jpg` | 1600 × 1040 reference sheet: fullmark, mark, plate, type, palette and wordmark. |
| `terminal.png` | 2000 × 1240 (@2x) paper terminal card: scrape, kb index, kb search, mcp. |
| `architecture.png` | 2400 × 1320 (@2x) architecture diagram: interfaces, engine, primitives, state. |

## Geometry

- **Mark** — 64-unit grid. Outer arch from x = 8 to x = 56, top at y = 7,
  baseline at y = 56, wall thickness 10 (inner radius 14). Halftone dot centred
  at (32, 23.4) with radius 4.4. Stream pill x = 27, y = 35, 10 × 21 units,
  radius 5. Everything meets the same baseline at y = 56.
- **Fullmark** — mark at scale 2.0, gap 22 units, wordmark baseline on the
  arch baseline; viewBox trimmed to ink with 6 units of padding.
- **Favicon** — mark at scale 0.78 on a 64-unit Crimson plate with radius 14.
- **Avatar** — mark at scale 5.6 on a full-bleed 512-unit Crimson square.

## Palette

Four colors and no accents. Tones come from opacity only.

| Name | Hex | Role |
| --- | --- | --- |
| Ink | `#1B0709` | Text, dark storage blocks, radial veils |
| Crimson | `#7A1218` | Primary mark, headings, plates, links |
| Paper | `#F6EDE1` | Page and card background |
| Bone | `#FBF3E6` | Reverse mark and text on Crimson, Ink or the halftone |

On the halftone plate the reverse (Bone) fullmark sits on the dark crimson sky
behind a soft ink veil, clear of the colonnade. The Crimson fullmark is never
set on the plate.

## Type

Three open-source families, all under the SIL Open Font License 1.1:

- **Bricolage Grotesque** — the wordmark. Copyright 2022 The Bricolage Grotesque
  Project Authors (https://github.com/ateliertriay/bricolage).
- **Geist** — text and UI. Copyright 2024 The Geist Project Authors
  (https://github.com/vercel/geist-font).
- **Geist Mono** — labels, code and meta. Copyright 2024 The Geist Project
  Authors (https://github.com/vercel/geist-font).

Every logotype SVG ships its letters as outlines: no font is embedded or needed
to render the marks. The landing page under `site/` self-hosts small woff2
subsets of the same families; their licence texts sit in `site/fonts/`.

## Voice

- **Tagline:** The web, sluiced.
- **Descriptor:** Local-first web knowledge engine for AI agents.
- **Eyebrow / meta convention:** uppercase Geist Mono, letter-spacing
  0.15–0.22 em, separated by `·`.
- Keep copy short, declarative and local-first. Never promise browser rendering
  or cloud scale that Sluice does not have.

## Usage rules

- On light backgrounds use `sluice-fullmark.svg`, `sluice-mark.svg` or
  `sluice-wordmark.svg`. On dark backgrounds, Crimson plates and the halftone
  plate use the `-reverse` files.
- Give the fullmark clear space of at least the arch's height on every side;
  do not set the mark below 16 px or the fullmark below 120 px wide.
- Do not recolor outside the four palette colors, stretch, rotate, add
  gradients, glows or drop shadows to the mark, or place the Crimson mark on
  the halftone plate.
- GitHub does not read the social preview or avatar from the repository:
  upload `avatar.png` in repository settings and `social-preview.jpg` as the
  social preview when the repo goes public.
- Badges in the README use the palette hexes (`7A1218`, `1B0709`, `F6EDE1`).

## Origin

The halftone plate is the supplied print of a crimson colonnade under a dotted
sky. The mark and wordmark were shaped from the source fonts with HarfBuzz
(`uharfbuzz`) and fontTools — variable-font instancing, glyph shaping and path
outlining — then emitted as static SVGs with fixed viewBoxes. The raster
sheets, banner, social card, terminal and architecture graphics were rendered
from HTML with headless Edge at 1× or 2× and saved as JPEG or PNG. The design
lab is not part of the repository; the files here are the single source of
truth.

## Regenerating

Edit the SVG or source image here, then regenerate the derived files:

- `favicon.ico` and `favicon-180.png` from `favicon.svg` (sizes 64/48/32/16).
- `avatar.png` (1024 px) and `apple-touch-icon.png` (180 px) from the Crimson
  plate geometry.
- `readme-banner.jpg`, `social-preview.jpg`, `brand-sheet.jpg`, `terminal.png`
  and `architecture.png` from the layout recipes described above.
