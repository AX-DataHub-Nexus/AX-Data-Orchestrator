# Nexus brand kit

> 한국어: GitHub 조직(AX-DataHub-Nexus) 아바타는 `nexus-square-512.png`, 문서·웹 헤더는 `nexus-lockup.svg`를 쓰세요.

The mark is an "N" drawn as a data route: two endpoints joined by one diagonal, with a blue node at the spot where the data lands.
Its geometry matches the console (`apps/control-center/src/lib/icons.tsx`, `public/brand/*`, `public/favicon.svg`). Change both together.

## Files

| File | Use |
|---|---|
| `nexus-square.svg`, `-256/-512/-1024.png` | GitHub org avatar, social profile, app icon. Ink tile, full-bleed square; the platform rounds or crops it. |
| `nexus-square-inverse.svg`, `-256/-512/-1024.png` | Same on a white tile, for dark surroundings. |
| `nexus-lockup.svg` / `.png` | Mark + "Nexus" on light backgrounds: site header, README, slides. |
| `nexus-lockup-inverse.svg` / `.png` | Mark + "Nexus" on dark backgrounds. |
| `nexus-wordmark.svg` / `.png` | "Nexus" alone, ink, where the mark is already shown nearby. |
| `nexus-wordmark-inverse.svg` / `.png` | "Nexus" alone, white, on dark backgrounds. |

Every SVG is built from paths with no fonts or external references. The PNGs are transparent, except the square ones, which are full-bleed.
Lockup PNGs are 1248x384 and wordmark PNGs are 1200x360.

## Rules

- Minimum size: square mark 16px (favicon), lockup 24px tall, wordmark 14px tall.
- Clear space: keep at least a quarter of the mark's height free on every side (8 units on the 32-unit tile).
- Do not recolor, stretch, rotate, outline, or add effects. The blue node is always blue.

## Colors

| Name | Hex | Use |
|---|---|---|
| Ink | `#191f28` | tile, wordmark on light |
| White | `#ffffff` | route on ink, wordmark on dark |
| Signal blue | `#2a6de6` | the landing node only |

## Re-exporting PNGs

The PNGs were rendered from the SVGs with Playwright Chromium (`omitBackground`), at the sizes above.
