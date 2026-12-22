# Bead Pattern Maker 🧶

Turn photos, pixel art, logos, and handwriting into **printable, buildable fuse-bead (Perler / 拼豆) pattern sheets** — with real purchasable bead codes, bead counts, physical sizing, and a measured similarity score.

[![Install with skills.sh](https://img.shields.io/badge/install-npx%20skills%20add-blue)](https://skills.sh)

```bash
npx skills add cup-code/bead-pattern-maker
```

## What you get

| Output | Description |
|---|---|
| **Symbol sheet** (the deliverable) | Printable grid with one symbol per bead color, ruler lines (bold every 10), center arrows, and a legend with bead codes, names, and exact counts |
| Optional: **Round-bead preview** (`--preview`) | A simulation of what the ironed piece will actually look like (beads are circles with holes — not squares) |
| Optional: **Shopping list CSV** (`--shopping-list`) | Excel-friendly purchasing list: symbol, brand code, color name, hex, count — exactly what to buy |
| Optional: **On-screen placement view** (`--html`) | Self-contained interactive HTML: put the pegboard next to your screen, click cells as you place beads; per-color and total progress persist automatically |
| **Fidelity report** | Finished bead face vs the original at a fixed size: outlier share ≤ 4% excellent · ≤ 8% acceptable · > 8% features are being lost. Tells you whether the bottleneck is grid size or color count |
| **Structure warnings** | Flags fragile 1-cell-wide bridges that may snap after ironing |

![Photo converted to a Perler-color pattern sheet](examples/photo_perler_sheet.png)

![Round-bead preview render](examples/photo_bead_preview.png)

## Why it's different

Most photo-to-bead converters just resize and posterize. This skill applies the
professional pipeline used by tools like pic2pat, MakeBead, and BeadMapper:

- **Perceptual color science** — quantization and bead matching happen in CIELAB
  (ΔE76), not raw RGB, so "close" colors match what your eye sees
- **Intent-driven background handling** — `--cutout border` empties the
  border-connected background for subject motifs; `--cutout auto` cuts only
  when the border is near-uniform; `--cutout off` keeps the whole frame as
  beads, a white background included. With no flag the frame is kept but a
  light border-connected background stays empty. Flat subject parts that are
  merely close to the background color (a cream pompom on white) survive the
  cutout
- **Type-aware resampling** — pixel art maps 1:1 with NEAREST (never re-averaged);
  photos downscale with linear-light area averaging (no aliasing, no darkening)
- **Real brand palettes** — snap every cell to the nearest actual bead color:
  built-in Perler (103 colors), or bring your own MARD / Artkal / Hama CSV
- **Board-aligned sizing** — 29×29 small boards, 52×52 large, 78/104 jumbo, or
  convert a physical target size ("15×10 cm") into cells; physical dimensions
  printed on the sheet (5 mm standard / 2.6 mm mini beads)
- **Measured grid sizing** — with no size given, the pattern is made on a
  **60×60 board** by default and the script prints the measured trade-off table
  next to it. It diagnoses the source (outline thickness, feature count/size,
  texture density), actually generates every board size 29/52/58/78/87/104, and
  measures each one against the original. It checks three requirements on every
  size — **color**
  (outlier share ≤ 8%), **structure** (≥ 90% of key features such as eyes,
  flowers and marks still exist as ≥ 3-cell shapes) and **outline** (a line
  needs ≥ 1 cell of width to stay continuous) — and names the smallest size
  that meets all of them (`--auto-size` generates that size instead). It prints
  a trade-off table (physical size, bead
  count, mean color difference, outlier share, feature survival, outline) and
  says what a smaller size would lose. `--suggest-only` prints the table
  as a dry run.
- **Sane color budgets** — 4-6 colors for kids' sprites, 8-12 standard, 15-25
  photo-grade; `--min-count` merges colors not worth buying a whole bag for
- **Optional Bayer dithering** for smooth gradients (off by default — scattered
  noise is unbuildable at bead scale)

## Usage

Ask your agent naturally ("turn this photo into a 29×29 Perler pattern"), or run
the deterministic script directly:

```bash
# Photo on real Perler colors, board-aligned (the pattern sheet is the only output)
python3 scripts/make_bead_pattern.py in.png out.png \
  --fit-board 29 --colors 16 --palette perler --min-count 15 --contrast 1.12

# Pixel art: native 1:1 grid, no resampling
python3 scripts/make_bead_pattern.py sprite.png out.png --grid 32x32 --resample nearest

# A 15×10 cm object made of 5 mm beads
python3 scripts/make_bead_pattern.py in.png out.png --physical 15x10

# Optional extras, only when wanted: round-bead preview + shopping list + placement view
python3 scripts/make_bead_pattern.py in.png out.png --palette perler --colors 16 \
  --min-count 15 --preview out_preview.png \
  --shopping-list out_list.csv --html out_view.html
```

Requirements: Python 3 with [Pillow](https://python-pillow.org) (`pip install Pillow`).
No numpy needed. Deterministic output (fixed RNG seed).

## Tests

```bash
python3 scripts/selftest.py        # ~20 s, synthetic fixtures drawn on the fly
```

Run it after every change to the script. It checks the rules above on
synthetic pictures (pompom kept by the cutout, soft edges removed, default
board, pixel art, legend invariants, brand palette, determinism, optional
outputs) and reports known defects as expected failures until they are fixed.

## Custom bead brand

Add your own palette as a CSV (`code,name,hex`) — see
[references/palettes/custom-template.csv](references/palettes/custom-template.csv) —
then use `--palette-csv your-brand.csv`. The sheet's legend will list the exact
purchasable codes.

## License

MIT
