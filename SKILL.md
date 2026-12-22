---
name: pindou-maker
description: Use when converting photos, illustrations, pixel art, logos, or isolated visual elements into printable fuse-bead or Perler-bead pattern sheets with real bead colors, counts, and similarity scoring. 拼豆图纸生成器：把照片、插画、像素画、Logo 转成可打印、可拼搭的拼豆（Perler / Hama / Artkal / MARD）图纸，带真实色号、每色颗数、实物尺寸和相似度评分。用户提到拼豆图纸、拼豆图案、fuse beads、perler beads、bead pattern 时使用。
---

# pindou-maker

Create accurate, buildable bead-pattern sheets from user images.

## Priorities

1. Preserve the user's selected source image. If the user points to a generated pixel image, do not return to an older photo.
2. Protect handwritten characters, symbols, eyes, logos, outlines, and silhouettes.
3. Fidelity to the source comes first. Respect an exact requested grid; otherwise default to a 60×60 board first and present the measured trade-off (beads vs likeness) next to it, so the user can ask for a larger size.
4. Quantize color in CIELAB, keep outlines near-black, and make every color worth buying a bag.
5. Judge likeness by the `FIDELITY` outlier share (finished beads vs original) and, when a visual check is needed, a round-bead preview written to a scratch path — never by the quantization mean or by eyeballing the symbol grid. Deliver the pattern sheet only; previews, shopping lists and placement views are opt-in extras (step 4).

## Workflow

1. **Classify the source** before converting:
   - **Pixel art / sprites** → use the native pixel size as the exact grid, `--resample nearest`. Never re-average pixels.
   - **Photos** → area resampling (auto), consider `--contrast 1.12 --saturation 1.15`, colors 15-25, `--dither bayer` only for smooth gradients.
   - **Logos / text / cutouts** → prefer a transparent PNG source; `--clean-edges` when edges are noisy.
1.5. **Background decision — driven by what the user asked for, never automatic-by-default**:
   - Source already has transparency → use as-is, no cutout.
   - User wants the whole image (scenery, full-bleed art, "整张图/满幅做成一幅画") → pass `--cutout off`; the background becomes beads like the rest, a white background included. Without any flag the frame is kept too, but a light background connected to the border stays empty (a white canvas around a motif).
   - User names the subject ("这个角色/这只猫/这个面包") on a full-frame image → add `--cutout border` so the background becomes empty cells.
   - Intent unclear → **ask one quick question** (只要主体还是整图满幅？) or use `--cutout auto`, which cuts only when the border is near-uniform (printed `CUTOUT=` line explains the decision; sources with transparency are always skipped). The cutout keeps flat subject parts that are merely close to the background colour (a cream pompom on white): parts attached to the subject are restored automatically and reported on the `CUTOUT=` line; soft edges such as shadows stay removed.
2. **Pick the grid** (one cell = one bead; 5 mm standard, 2.6 mm mini):
   - **No size given → the 60×60 board first.** Run with no size flags: the pattern is generated on a 60×60 board (long edge 60 cells, aspect preserved) and the measured trade-off table is printed next to it; `DEFAULT_BOARD=` names the size the evaluation recommends instead. Report that to the user — what the default loses, what the larger size costs in beads — and let them ask for it. `--auto-size` generates the evaluated size directly; `--suggest-only` prints the table without generating. The evaluation (a) diagnoses the source — outline thickness, number and size of small color features, texture density; (b) generates every board size 29/52/58/78/87/104 and measures each against the original; (c) checks three independent requirements on each — **color** (outlier share ≤ 8%: how much of the source ends up badly off-color), **structure** (≥ 90% of the key features — eyes, flowers, marks, weighted by prominence — still exist as ≥ 3-cell shapes of roughly their own color) and **outline** (a line needs ≥ 1 cell of width to stay continuous); and (d) recommends the smallest size that meets all three. When no size meets the color target it still enforces structure and outline, steps up when a larger size within 2× the beads removes ≥ 3 points of outliers, and names the requirement that is binding. Small/pixel sources map natively 1:1.
   - **Show the user the trade-off table.** Each row gives physical size, bead count, mean color difference, outlier share, feature survival and outline continuity; the `SIZE_FIDELITY` lines name the recommendation, say what the next smaller size would lose, and what limits it. When likeness is the top priority, quote this table and let the user choose how many beads they will spend — never silently pick the cheapest row.
   - **Read the fidelity line, not the mean.** `FIDELITY dE76 … over15=…%` compares the finished bead face with the original at a fixed size. Mean difference is dominated by large flat areas and hides lost detail; the outlier share is what exposes missing flowers, eyes, outlines. `QUANTIZE …` only measures palette error and is blind to grid size — do not use it to judge likeness.
   - **When fidelity is capped**, the printed note tells which lever works: a small remaining gain means the bottleneck is color (raise `--colors` or switch to a 200+ color palette); a large gain means more grid helps (choose the largest size the user will build). The table is measured with the palette actually requested, so a brand palette's coverage limits show up before anything is built.
   - Or choose by purpose when the user names one:

   | Purpose | Long edge | Boards |
   |---|---|---|
   | Kids sprite / coaster | 29 | 1 small square |
   | Standard work | 52 or 58 | large board or 2×29 |
   | Handwriting / logos | ≥ 58 | 2×29+ |
   | Photo-grade | 78-104 | jumbo or 4×29 |

   Use `--physical WxHcm` when the user names a target object size, `--fit-board 29|52` to snap to board multiples. Explicit sizes always win over the advisor.
3. **Pick colors and brand**:
   - Color budget: < 40 cells → 4-6; standard → 8-12; photo-grade → 15-25. Add `--min-count 15` so no color needs a bag for a handful of beads.
   - **Brand decision** — the legend should list purchasable codes whenever the piece will really be built:
     - User names a brand → use it: `--palette perler` (built-in) or `--palette-csv <file>` for MARD/Artkal/Hama CSVs (see [references/palettes/](references/palettes/); help the user fill a custom CSV from their brand's color chart if none exists yet).
     - Brand unknown but the user will build it → **ask one quick question** (Perler / Hama / Artkal / MARD 国产 / other), and recommend by need: photo-grade with many colors → Artkal or MARD (200+ colors); classic work → Perler (~103) or Hama (~92); easy to buy in China → MARD.
     - User only wants a preview, or says "any beads" → fall back to generic colors, and say plainly that the legend hex values are not purchasable codes until a brand is chosen.
4. **Run** `scripts/make_bead_pattern.py` (pure PIL, deterministic). Put user-facing output in the active workspace `outputs/` directory.

   ```bash
   # the default: the pattern sheet is the only deliverable
   python3 scripts/make_bead_pattern.py in.png out.png --fit-board 29 --colors 16 \
     --palette perler --min-count 15
   # pixel art: native 1:1 grid, no resampling
   python3 scripts/make_bead_pattern.py sprite.png out.png --grid 32x32 --resample nearest
   # 15x10 cm object with 5 mm beads
   python3 scripts/make_bead_pattern.py in.png out.png --physical 15x10
   # legacy commands (--grid WxH / --long-edge N / --colors N / --clean-edges) still work
   ```

   **Deliver the pattern sheet only.** It is the one user-facing output. Do not hand over a
   round-bead preview, a shopping-list CSV or an HTML placement view unless the user asks for
   them. They stay available as opt-in flags: `--preview` (round-bead simulation),
   `--shopping-list` (Excel-friendly CSV: symbol, brand code, name, hex, count) and `--html`
   (self-contained interactive placement view with saved progress). A preview may still be
   written to a scratch location for self-inspection; it is not part of the delivered output.

5. **Read the printed report.** The line that decides acceptance is
   `FIDELITY dE76 mean=… over15=…%` (finished bead face vs the original, fixed size):
   over15 ≤ 4% excellent · ≤ 8% acceptable · > 8% features are being lost — raise the grid, raise `--colors`, or switch palette before changing the design. `QUANTIZE …` is palette error only and must never be used to justify a grid size. `WARN_BRIDGES` lists fragile 1-cell-wide spots — widen them or warn the user.
   Outline and detail handling is automatic: area resampling pre-sharpens (`--sharpen`, auto 60) so thin outlines survive cell averaging, boundary cells weight core subject colors over the AA fringe, and both palettes run a detail-rescue pass (`DETAIL_RESCUE=` line) that adds up to 6 detail-only colors: brand mode re-maps badly mismatched cells to their true nearest brand color, generic mode restores the exact source color where it recurs in ≥ 3 cells (k-means can otherwise deny eye pupils and small marks a cluster of their own). If edges still look washed out, raise `--sharpen` to 100-150; if key details are still off, the brand palette simply lacks that hue — switch palette (Artkal/MARD have 200+ colors) before blaming the grid.
6. **Inspect** the full-resolution sheet: grid size, symbols, palette, counts, empty background, center arrows, physical size, and preservation of protected markings. To judge likeness visually, render a round-bead preview to a scratch path and look at it — do not deliver it. If letters drift, increase grid resolution before changing the design.

For detailed acceptance criteria, read [references/quality-rules.md](references/quality-rules.md).

After any change to `scripts/make_bead_pattern.py`, run `python3 scripts/selftest.py` (~20 s, synthetic fixtures) and, when a folder of real images with an `expected.json` is available, `python3 scripts/selftest.py --images <folder>`. A failed check means the change is not ready: do not use the skill with it.
