# Quality Rules

Checkable acceptance rules, organized by the four dimensions of the craft.
The most recently selected image is authoritative; never return to an older source.

## 1. Size (一格 = 一颗豆 = 一个物理长度)

- One cell = one bead = one pitch: 5 mm standard (MIDI) or 2.6 mm mini.
  Physical size = grid cells × pitch. It must be printed on the sheet.
- Prefer board-aligned long edges: 29 (one small square board), 52 (large board),
  58 (2×29), 78 or 104 (jumbo boards / multi-board). A "floating" size like 60
  forces staggered board joins.
- Minimum resolution by content: handwriting/logos ≥ 58 long edge; faces ≥ 40
  (eyes must keep ≥ 2×2 cells); simple kids' sprites fit 29.
- Pixel art must map 1:1 — pass the sprite's native pixel dimensions as `--grid`
  and never let the resampler invent colors (`--resample nearest`).
- User-specified exact grid always wins. `--physical WxHcm` converts a target
  object size into cells using the bead pitch.

## 2. Color count and palette (繁简 = 成本/效果权衡)

- Quantize in CIELAB, never raw RGB. Generic mode: k-means (fixed seed,
  deterministic). Brand mode: snap every cell to the nearest real bead color by
  ΔE76, then prune to the requested count.
- Color budget by grid: < 40 cells → 4-6 colors; standard work → 8-12;
  photo-realistic large grids → 15-25. More colors on a small grid is mud, not detail.
- Every surviving color should be worth buying: with `--min-count N` (recommend
  10-20) no palette color may appear in fewer than N cells.
- Keep near-black for outlines and handwriting; never merge it away.
- Dithering is OFF by default (scattered error-diffusion noise is unbuildable at
  bead scale). Only enable `--dither bayer` for smooth gradients on large grids,
  and check the round-bead preview before accepting it.
- Brand palettes are the professional path: `--palette perler` or
  `--palette-csv` with a code,name,hex file. Hex colors are generic unless a
  brand palette is active.
- Outlines must survive conversion: with area resampling the automatic
  pre-sharpen (auto 60, `--sharpen` to tune) and alpha² boundary weighting keep
  dark outlines dark. A washed-out or muddy outline rim is a defect — raise
  `--sharpen` (100-150) or check the cutout tolerance before accepting.
- Small detail colors (eyes, blush, marks) are protected by the detail-rescue
  pass in brand mode (`DETAIL_RESCUE=` printed): badly mismatched cells re-map
  to their true nearest brand color at the cost of up to 6 extra small-count
  colors. If a key detail is still wrong, the palette lacks that hue — switch
  brand (Artkal/MARD, 200+ colors) rather than adding grid cells.
- When the brand is unknown but the piece will really be built, ask the user
  which brand they buy (or recommend: many-color photo work → Artkal/MARD with
  200+ colors; classic work → Perler ~103 / Hama ~92; common in China → MARD).
  Never present generic hex values as purchasable codes.

## 3. Similarity (数字判断，不靠肉眼)

- Photos downscale with linear-light area averaging (`RESAMPLE=area` in the
  output); pixel art with NEAREST. A photo processed with NEAREST is a defect.
- **Default board: 60×60.** With no size requested, generate on a 60×60 board
  (long edge 60) first. The script still diagnoses the source (outline
  thickness, feature count and size, texture density), generates every board
  size 29/52/58/78/87/104 and measures each against the original; present that
  table and say what the default loses against the evaluated size. The user
  decides whether to spend more beads; `--auto-size` takes the evaluated size.
- Acceptance metric is `FIDELITY … over15`: share of source points whose color
  is badly wrong on the finished bead face. ≤ 4% excellent, ≤ 8% acceptable,
  > 8% means features are being lost. The mean is dominated by flat areas and
  hides lost detail; `QUANTIZE` only measures palette error and is blind to grid
  size. Never justify a grid size with either of those.
- Three requirements decide a size, each measured rather than estimated:
  **color** — outlier share ≤ 8%; **structure** — at least 90% of the key
  features (area-weighted, so prominent ones matter most) keep ≥ 3 cells of
  roughly their own source color; **outline** — measured outline width ≥ 1 cell,
  because a thinner line cannot be continuous. Structure and outline are hard
  requirements whenever some size can meet them; color is best effort.
- Key features are compact high-contrast blobs found after removing thin lines.
  A connected outline must not be allowed to merge eyes, flowers and marks into
  one blob — such a blob "survives" at every size and protects nothing. Feature
  survival can dip at a single size when a feature sits right at the 3-cell
  limit; read the column as a trend, and check the preview for that row.
- When fidelity stays above target at the largest size, identify the lever:
  little remaining gain → color is the bottleneck (more `--colors`, or a
  200+ color palette); large remaining gain → more grid still helps (offer the
  largest size the user will build). The table uses the palette actually
  requested, so brand coverage limits are visible up front.
- Contrast/saturation boosts deliberately shift colors, so fidelity drops
  slightly — that is expected; judge enhanced runs primarily via the preview.
- The round-bead `--preview` render (written to a scratch path, not delivered) is
  the ground truth for "what will this look like ironed"; the symbol sheet is for
  assembly, not for judging likeness.

## 4. Sheet and structure (专业输出物规范)

- The pattern sheet is the only deliverable. `--preview`, `--shopping-list` and
  `--html` are opt-in extras, produced only when the user asks for them; a preview
  written for self-inspection stays outside the delivered output.
- Background rules: alpha < 90 (or < 35% cell coverage) is empty; light neutral
  cells are empty only when connected to the grid border — interior whites
  (eyes, highlights) are subject colors and must survive. Exception: with an
  explicit `--cutout off` the frame is kept whole, border-connected light
  cells included.
- Cutout is a user-intent decision, not a default: full-scene requests keep the
  whole frame; subject-motif requests run `--cutout border`; ambiguous requests
  ask or use `--cutout auto`. The printed `CUTOUT=` line must match the user's
  intent — a cut background on a "full picture" request (or vice versa) is a defect.
- A subject part that is merely close to the background color (cream on white)
  must survive the cutout: flat parts attached to the subject are restored
  automatically and reported on the `CUTOUT=` line. Check the pom-pom, the
  highlight, the pale patch — a missing one is a defect.
- Every colored cell carries exactly one symbol; symbols are unique; legend
  counts sum to the bead total; beads + blanks = width × height.
- The sheet must show: ruler lines (bold every 10, medium every 5), center
  arrows at top and left, legend with bead codes/counts, total, and physical size.
- `WARN_BRIDGES` in the output lists 1-cell-wide bridges (articulation points);
  warn the user they are fragile after ironing, or widen them to 2 cells.
- `--clean-edges` is one conservative pass: remove isolated cells and one-cell
  spurs only. It must not smooth intentional corners, close holes, or erase
  thin strokes, serifs, handwriting, eyes, or logo marks.
- Reject: clipped rows/columns or legend, background halos, stray edge cells,
  broken outlines, newly closed holes, illegible symbols, lost protected
  markings, and outputs derived from an older source image.
