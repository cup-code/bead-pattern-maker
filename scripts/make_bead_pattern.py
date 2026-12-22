#!/usr/bin/env python3
"""Convert an image into a printable fuse-bead (拼豆) pattern sheet.

Professional pipeline (mirrors pic2pat / Beadstorm-class tools):
  1. grid sizing        --grid / --long-edge / --physical(cm) / --fit-board(29|52)
  2. resampling         pixel art -> NEAREST (1:1 native mapping);
                         photos -> linear-light area average (alpha-weighted)
  3. quantization       generic: Lab-space k-means (k-means++, fixed seed);
                         brand:   snap every cell to the nearest real bead color by dE76
  4. refinement         optional Bayer ordered dithering, rare-color merging (--min-count),
                         conservative edge cleanup (--clean-edges)
  5. analysis           per-cell dE76 similarity report vs the source average,
                         fragile 1-cell-bridge (articulation point) warnings
  6. output             symbol sheet (ruler/center arrows/board lines/legend with real
                         bead codes, counts, physical size) + optional round-bead preview

Pure PIL + stdlib; no numpy required. Deterministic (fixed RNG seed).
"""
import argparse, csv, json, math, random
from collections import Counter, deque
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

# ---------------- color science ----------------
def _s2l(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

def _l2s(v):
    v = v / 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
    return int(round(min(1.0, max(0.0, v)) * 255))

LIN = [_s2l(c) for c in range(256)]

@lru_cache(maxsize=200000)
def rgb_to_lab(rgb):
    r, g, b = rgb
    rl, gl, bl = LIN[r], LIN[g], LIN[b]
    X = rl*.4124564+gl*.3575761+bl*.1804375; Y = rl*.2126729+gl*.7151522+bl*.0721750; Z = rl*.0193339+gl*.1191920+bl*.9503041
    f = lambda t: t ** (1/3) if t > 216/24389 else t * 841/108 + 4/29
    fx, fy, fz = f(X/.95047), f(Y), f(Z/1.08883)
    return (116*fy-16, 500*(fx-fy), 200*(fy-fz))

def lab_to_rgb(lab):
    L, a, b = lab
    fy = (L+16)/116; fx = fy+a/500; fz = fy-b/200
    fin = lambda t: t**3 if t > 6/29 else (t-4/29)*108/841
    X, Y, Z = fin(fx)*.95047, fin(fy), fin(fz)*1.08883
    rl = X* 3.2404542+Y*-1.5371385+Z*-.4985314
    gl = X*-.9692660+Y* 1.8760108+Z* .0415560
    bl = X* .0556434+Y*-.2040259+Z* 1.0572252
    return (_l2s(rl), _l2s(gl), _l2s(bl))

def dE(a, b):
    return ((a[0]-b[0])**2 + (a[1]-b[1])**2 + (a[2]-b[2])**2) ** .5

def lum(rgb):
    return .2126*rgb[0] + .7152*rgb[1] + .0722*rgb[2]

def darken(rgb, k):
    return tuple(int(c*k) for c in rgb)

# ---------------- grid sizing ----------------
def grid_arg(v):
    try:
        w, h = map(int, v.lower().split('x', 1))
    except Exception as e:
        raise argparse.ArgumentTypeError('use WIDTHxHEIGHT') from e
    if not (1 <= w <= 256 and 1 <= h <= 256):
        raise argparse.ArgumentTypeError('dimensions must be 1..256')
    return w, h

def cm_arg(v):
    try:
        w, h = map(float, v.lower().split('x', 1))
    except Exception as e:
        raise argparse.ArgumentTypeError('use WIDTHxHEIGHT in cm, e.g. 15x10') from e
    if not (0.5 <= w <= 200 and 0.5 <= h <= 200):
        raise argparse.ArgumentTypeError('cm dimensions must be 0.5..200')
    return w, h

def compute_grid(a, src):
    w, h = src.size
    if a.grid:
        return a.grid
    if a.physical:
        gw = max(1, min(256, round(a.physical[0] * 10 / a.bead_size)))
        gh = max(1, min(256, round(a.physical[1] * 10 / a.bead_size)))
        return gw, gh
    target = a.long_edge if a.long_edge else 60
    if a.fit_board:
        k = max(1, round(target / a.fit_board))
        target = k * a.fit_board
    if not 1 <= target <= 256:
        raise argparse.ArgumentTypeError('long edge must be 1..256')
    if w >= h:
        return target, max(1, round(target * h / w))
    return max(1, round(target * w / h)), target

BOARD_SIZES = (29, 52, 58, 78, 87, 104)
DEFAULT_BOARD = 60     # default when no size is requested: fits a 60x60 pegboard

# ---------------- background cutout ----------------
def border_stats(im):
    """Dominant border color (Lab) and the fraction of border pixels near it."""
    W, H = im.size
    px = im.load()
    border = Counter()
    for x in range(0, W, 7):
        for y in list(range(0, 40, 4)) + list(range(H-40, H, 4)):
            border[px[x, y][:3]] += 1
    for y in range(0, H, 7):
        for x in list(range(0, 40, 4)) + list(range(W-40, W, 4)):
            border[px[x, y][:3]] += 1
    ref_rgb, ref_n = border.most_common(1)[0]
    ref = rgb_to_lab(ref_rgb)
    near = sum(n for c, n in border.items() if dE(rgb_to_lab(c), ref) < 14.0)
    return ref, near / sum(border.values())

def cutout_tolerance(im, ref):
    """How far a subject part must stand out from the background color to be
    restored after the cutout (see restore_flat_parts): just beyond the
    background's own noise, 2.5x the 99th percentile of the outer band,
    clamped to 4..14 dE. Anything fainter cannot be told from the background."""
    W, H = im.size
    px = im.load()
    band = max(8, round(0.08 * min(W, H)))
    step = max(1, min(W, H) // 400)
    vals = []
    for y in range(0, H, step):
        for x in range(0, W, step):
            if band <= x < W - band and band <= y < H - band:
                continue                       # subject area, not background noise
            d = dE(rgb_to_lab(px[x, y][:3]), ref)
            if d < 30:
                vals.append(d)
    if not vals:
        return 14.0
    vals.sort()
    return min(14.0, max(4.0, 2.5 * vals[int(0.99 * (len(vals) - 1))]))


FLAT_DE = 3.0      # color range over the probe span that still counts as one flat color

def restore_flat_parts(px, ref, dmap, mask, thresh, radius):
    """Give back flooded pixels that belong to a flat, compact subject part
    attached to the rest of the subject. Such a part can differ from the
    background by less than the flood tolerance (a cream pom-pom on white is
    ~12 dE away) and would otherwise be removed. A pixel counts as flat when
    the color does not change between opposite points `radius` px away, so
    soft ramps - shadow edges, glows, anti-aliasing - never qualify.
    Returns the number of restored pixels; edits `mask` in place."""
    W, H = mask.size
    N = W * H
    dp, mp = dmap.load(), mask.load()
    mdata = mask.tobytes()

    def de(x, y):
        d = dp[x, y]
        if d < 0:
            d = dp[x, y] = dE(rgb_to_lab(px[x, y][:3]), ref)
        return d

    cand = bytearray(N)                       # flooded pixels that stand out from the background
    pos = mdata.find(255)
    while pos >= 0:
        x, y = pos % W, pos // W
        if de(x, y) >= thresh:
            cand[pos] = 1
        pos = mdata.find(255, pos + 1)
    if not any(cand):
        return 0
    ON = bytes(255 if v else 0 for v in range(256))
    cimg = Image.frombytes('L', (W, H), bytes(cand).translate(ON))   # candidates as 0/255
    zone = cimg
    for _ in range(radius):                   # everything within `radius` px of a candidate
        zone = zone.filter(ImageFilter.MaxFilter(3))
    zdata = zone.tobytes()
    d4 = Image.new('L', (W, H), 0)            # dE x4 (0.25 steps); 0 outside the zone
    q = d4.load()
    pos = zdata.find(255)
    while pos >= 0:
        x, y = pos % W, pos // W
        q[x, y] = min(255, int(de(x, y) * 4))
        pos = zdata.find(255, pos + 1)
    lo = hi = d4                              # color range over the center and 4 probes
    for dx, dy in ((radius, 0), (-radius, 0), (0, radius), (0, -radius)):
        t = Image.new('L', (W, H), 0)
        t.paste(d4, (dx, dy))
        lo = ImageChops.darker(lo, t)
        hi = ImageChops.lighter(hi, t)
    core = ImageChops.subtract(hi, lo).point(lambda v: 255 if v <= FLAT_DE * 4 else 0)
    kdata = ImageChops.multiply(core, cimg).tobytes()

    offs = (-W - 1, -W, -W + 1, -1, 1, W - 1, W, W + 1)
    attached = bytearray(N)                   # candidates connected to the kept subject
    todo = deque()
    pos = cand.find(1)
    while pos >= 0:
        x = pos % W
        for o in offs:
            j = pos + o
            if 0 <= j < N and abs(j % W - x) <= 1 and mdata[j] == 0:
                attached[pos] = 1; todo.append(pos)
                break
        pos = cand.find(1, pos + 1)
    while todo:
        i = todo.popleft()
        x = i % W
        for o in offs:
            j = i + o
            if 0 <= j < N and abs(j % W - x) <= 1 and cand[j] and not attached[j]:
                attached[j] = 1; todo.append(j)
    seed = bytearray(N)                       # flat cores big enough to be a real part
    seen = bytearray(N)
    pos = kdata.find(255)
    while pos >= 0:
        if attached[pos] and not seen[pos]:
            comp = [pos]; seen[pos] = 1; todo = deque([pos])
            while todo:
                i = todo.popleft()
                x = i % W
                for o in offs:
                    j = i + o
                    if 0 <= j < N and abs(j % W - x) <= 1 and kdata[j] == 255 and not seen[j]:
                        seen[j] = 1; comp.append(j); todo.append(j)
            if len(comp) >= radius * radius:
                for i in comp:
                    seed[i] = 1
        pos = kdata.find(255, pos + 1)
    restored = bytearray(N)                   # grow each core back out over its own part
    frontier = []
    pos = seed.find(1)
    while pos >= 0:
        restored[pos] = 1; frontier.append(pos)
        pos = seed.find(1, pos + 1)
    for _ in range(radius):
        nxt = []
        for i in frontier:
            x = i % W
            for o in offs:
                j = i + o
                if 0 <= j < N and abs(j % W - x) <= 1 and cand[j] and attached[j] and not restored[j]:
                    restored[j] = 1; nxt.append(j)
        frontier = nxt
        if not frontier:
            break
    pos = restored.find(1)
    while pos >= 0:
        mp[pos % W, pos // W] = 0
        pos = restored.find(1, pos + 1)
    return sum(restored)

def cutout_background(im, tol=14.0):
    """Flood the border-connected near-uniform background and make it transparent.
    Interior colors within tolerance stay (eyes, highlights) because the flood
    cannot pass the subject outline. Subject parts that are merely close to the
    background color and touch it (a cream pom-pom on white is ~12 dE away)
    are flooded as well, so flat ones are given back afterwards
    (restore_flat_parts); soft edges such as shadows stay removed.
    Returns (RGBA copy, kept share of the frame, restored pixels)."""
    W, H = im.size
    px = im.load()
    ref, _ = border_stats(im)
    dmap = Image.new('F', (W, H), -1.0)     # dE from the background, -1 = not evaluated yet
    dp = dmap.load()

    def near(x, y):
        d = dp[x, y]
        if d < 0:
            d = dp[x, y] = dE(rgb_to_lab(px[x, y][:3]), ref)
        return d < tol

    mask = Image.new('L', (W, H), 0)
    mp = mask.load()
    stack = []
    for x in range(W):
        for y in (0, H-1):
            if near(x, y):
                mp[x, y] = 255; stack.append((x, y))
    for y in range(H):
        for x in (0, W-1):
            if not mp[x, y] and near(x, y):
                mp[x, y] = 255; stack.append((x, y))
    while stack:
        x, y = stack.pop()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x+dx, y+dy
            if 0 <= nx < W and 0 <= ny < H and not mp[nx, ny] and near(nx, ny):
                mp[nx, ny] = 255; stack.append((nx, ny))
    thresh = cutout_tolerance(im, ref)
    restored = 0
    if thresh < tol:
        restored = restore_flat_parts(px, ref, dmap, mask, thresh, max(3, min(16, round(min(W, H) / 50))))
    mask = mask.filter(ImageFilter.MaxFilter(3))  # eat the AA fringe only; keep the subject outline
    out = im.copy()
    out.putalpha(mask.point(lambda v: 0 if v > 127 else 255))
    kept = sum(mask.histogram()[:128]) / (W*H)
    return out, kept, restored

def size_advisor(src):
    """Detail-retention analysis: for every board-aligned candidate grid size,
    measure how much the image loses (mean dE76 after down->NEAREST-up vs the
    source at a common working size). Returns (report, kind, value) where value
    is a chosen long edge (kind='board') or an exact native grid (kind='native')."""
    w, h = src.size
    src_long = max(w, h)
    # small/pixel sources: 1:1 native mapping is the only lossless option
    if src_long <= 116:
        return (f'source {w}x{h} is small ({src_long}px long edge); native 1:1 mapping '
                f'keeps every pixel exact'), 'native', (w, h)
    work = 512
    iw, ih = (work, max(1, round(work*h/w))) if w >= h else (max(1, round(work*w/h)), work)
    base = src.convert('RGB').resize((iw, ih), Image.Resampling.BOX)
    bp = base.load()
    step = max(1, iw // 128)
    def loss_at(L):
        if w >= h:
            gw, gh = L, max(1, round(L*ih/iw))
        else:
            gw, gh = max(1, round(L*iw/ih)), L
        up = base.resize((gw, gh), Image.Resampling.BOX).resize((iw, ih), Image.Resampling.NEAREST)
        sp = up.load()
        tot = n = 0
        for y in range(0, ih, step):
            for x in range(0, iw, step):
                tot += dE(rgb_to_lab(bp[x, y]), rgb_to_lab(sp[x, y])); n += 1
        return tot / n if n else 0.0
    cands = [L for L in BOARD_SIZES if L <= min(104, src_long)] or [min(104, src_long)]
    losses = [(L, loss_at(L)) for L in cands]
    chosen = cands[-1]
    reason = 'detail keeps improving up to the largest candidate'
    for i, (L, v) in enumerate(losses):
        nxt = losses[i+1][1] if i+1 < len(losses) else 0.0
        if v < 8.0 and v - nxt < 1.0:
            chosen, reason = L, f'diminishing returns beyond {L} (loss {v:.1f}, next gain <1.0)'
            break
    table = ' | '.join(f'{L}:{v:.1f}' for L, v in losses)
    return f'{table} -> {chosen} ({reason})', 'board', chosen

def measure_detail(src):
    """Fidelity-first source measurements, in fractions of the long edge:
      outline_px  - thickness of dark outline strokes (0 if none)
      feature_px  - median size of small interior color features (marks, eyes, flowers)
      features    - how many such features exist
      complexity  - 0..1 share of working pixels whose color differs strongly from a
                    heavily blurred version (texture / busy detail density)
    These tell which grid a pattern needs before anything is generated."""
    w, h = src.size
    work = 360
    iw, ih = (work, max(1, round(work*h/w))) if w >= h else (max(1, round(work*w/h)), work)
    im = src.convert('RGBA').resize((iw, ih), Image.Resampling.BOX)
    r, g, b, al = im.split()
    rgb = Image.merge('RGB', (r, g, b)).filter(ImageFilter.UnsharpMask(2, 60, 2))
    px = rgb.load(); ap = al.load()
    W, H = rgb.size
    long_px = max(W, H)
    vis = [[ap[x, y] > 128 for x in range(W)] for y in range(H)]
    def inside(x, y):
        return 0 <= x < W and 0 <= y < H and vis[y][x]
    # --- outline thickness: run lengths of dark pixels along rows and columns
    lumm = [[.2126*px[x, y][0]+.7152*px[x, y][1]+.0722*px[x, y][2] for x in range(W)] for y in range(H)]
    dark = lambda x, y: inside(x, y) and lumm[y][x] < 80
    runs = []
    for y in range(0, H, 3):
        run = 0
        for x in range(W):
            if dark(x, y): run += 1
            elif run:
                runs.append(run); run = 0
    for x in range(0, W, 3):
        run = 0
        for y in range(H):
            if dark(x, y): run += 1
            elif run:
                runs.append(run); run = 0
    # An outline is *thin*: most dark pixels must sit in short strokes. Large dark
    # areas (shadows, night photos, black fills) are not outlines.
    total_dark = sum(runs)
    thin = [v for v in runs if 2 <= v <= long_px * 0.06]
    outline_px = 0.0
    if total_dark and sum(thin) / total_dark > 0.6 and len(thin) >= 12:
        outline_px = float(__import__('statistics').median(thin))
    # --- bounding box of visible content: the grid covers the subject, not the canvas
    xs = [x for y in range(H) for x in range(W) if vis[y][x]]
    ys = [y for y in range(H) for x in range(W) if vis[y][x]]
    bx0, bx1, by0, by1 = min(xs), max(xs), min(ys), max(ys)
    subj_long = max(bx1-bx0+1, by1-by0+1)
    # --- small interior color features: cells differing strongly from local mean
    blur = rgb.filter(ImageFilter.GaussianBlur(work // 36))
    bp = blur.load()
    feat = [[False]*W for _ in range(H)]
    for y in range(H):
        for x in range(W):
            if inside(x, y) and dE(rgb_to_lab(px[x, y]), rgb_to_lab(bp[x, y])) > 22:
                feat[y][x] = True
    seen = [[False]*W for _ in range(H)]; sizes = []
    for y in range(H):
        for x in range(W):
            if feat[y][x] and not seen[y][x]:
                stack = [(x, y)]; seen[y][x] = True; n = 0
                while stack:
                    cx, cy = stack.pop(); n += 1
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = cx+dx, cy+dy
                        if 0 <= nx < W and 0 <= ny < H and feat[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True; stack.append((nx, ny))
                # ignore specks (<3px side): paper grain / JPEG noise, not design features
                if n >= 9:
                    sizes.append(n)
    sizes.sort()
    if sizes:
        k = max(1, len(sizes) // 2)          # median feature = the "typical mark"
        feature_px = sizes[k-1] ** .5
        features = len(sizes)
    else:
        feature_px, features = 0.0, 0
    # --- texture density
    n = diff = 0
    for y in range(0, H, 2):
        for x in range(0, W, 2):
            if not inside(x, y):
                continue
            n += 1
            if dE(rgb_to_lab(px[x, y]), rgb_to_lab(bp[x, y])) > 12:
                diff += 1
    return {'outline_px': outline_px / subj_long,
            'feature_px': feature_px / subj_long,
            'features': features,
            'complexity': diff / max(1, n)}

def _grid_for_long(src, L):
    """Grid whose long edge is L cells, aspect ratio preserved."""
    w, h = src.size
    if w >= h:
        return L, max(1, round(L*h/w))
    return max(1, round(L*w/h)), L

# ---------------- resampling ----------------
def is_checker(rgb):
    r, g, b = rgb
    return min(r, g, b) > 185 and max(r, g, b) - min(r, g, b) < 18

def choose_resample(src, gw, gh):
    """Pixel art keeps crisp NEAREST mapping; photos get area averaging."""
    w, h = src.size
    if w <= gw and h <= gh:
        return 'nearest'  # upscaling: never invent intermediate colors
    thumb = src.convert('RGB').copy()
    thumb.thumbnail((512, 512))
    n = thumb.getcolors(256)  # None when more than 256 distinct colors
    return 'nearest' if n is not None else 'area'

def strip_border_neutrals(cells, gw, gh):
    """Light-neutral cells connected to the grid border are background (alpha
    checkers, white canvases); interior neutrals are real subject colors."""
    border = set()
    for x in range(gw):
        border.add((x, 0)); border.add((x, gh-1))
    for y in range(gh):
        border.add((0, y)); border.add((gw-1, y))
    stack = [(x, y) for x, y in border if cells[y*gw+x] and is_checker(cells[y*gw+x])]
    seen = set(stack)
    while stack:
        x, y = stack.pop()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                nx, ny = x+dx, y+dy
                if 0 <= nx < gw and 0 <= ny < gh and (nx, ny) not in seen:
                    c = cells[ny*gw+nx]
                    if c and is_checker(c):
                        seen.add((nx, ny)); stack.append((nx, ny))
    return [None if (x, y) in seen else c for c, (x, y) in zip(cells, ((x, y) for y in range(gh) for x in range(gw)))]

def cells_nearest(src, gw, gh, strip=True):
    """Pixel-art path: NEAREST sample; low alpha -> empty."""
    im = src.resize((gw, gh), Image.Resampling.NEAREST)
    px = im.load()
    out = []
    for y in range(gh):
        for x in range(gw):
            r, g, b, al = px[x, y]
            out.append(None if al < 90 else (r, g, b))
    return strip_border_neutrals(out, gw, gh) if strip else out

def cells_area(src, gw, gh, strip=True):
    """Linear-light, alpha-weighted box average. Each cell = physical bead."""
    iw, ih = gw * 4, gh * 4
    im = src if src.size[0] <= iw and src.size[1] <= ih else src.resize((iw, ih), Image.Resampling.BOX)
    px = im.load()
    W, H = im.size
    sx, sy = W / gw, H / gh
    out = []
    for y in range(gh):
        y0, y1 = y*sy, (y+1)*sy
        for x in range(gw):
            x0, x1 = x*sx, (x+1)*sx
            rl = gl = bl = wt = cov = 0.0
            for yy in range(int(y0), min(H, math.ceil(y1 - 1e-9))):
                ay = min(y1, yy+1) - max(y0, yy)
                if ay <= 0:
                    continue
                for xx in range(int(x0), min(W, math.ceil(x1 - 1e-9))):
                    ax = min(x1, xx+1) - max(x0, xx)
                    if ax <= 0:
                        continue
                    r, g, b, al = px[xx, yy]
                    a = al / 255.0
                    if a <= 0:
                        continue
                    w = ax * ay * a * a  # alpha^2: boundary cells favor core subject color
                    rl += LIN[r]*w; gl += LIN[g]*w; bl += LIN[b]*w; wt += w
                    cov += ax * ay * a
            # alpha coverage below ~35% of the cell -> empty (matches alpha<90 rule)
            if cov < sx * sy * 0.35 or wt <= 0:
                out.append(None)
                continue
            out.append((_l2s(rl/wt), _l2s(gl/wt), _l2s(bl/wt)))
    return strip_border_neutrals(out, gw, gh) if strip else out

# ---------------- quantization ----------------
def unique_colors(cells):
    """Counter of exact colors; folded to <=4096 bins (weighted linear mean) when huge."""
    exact = Counter(c for c in cells if c)
    if len(exact) <= 5000:
        return exact
    bins = {}
    for rgb, n in exact.items():
        key = (rgb[0] >> 4, rgb[1] >> 4, rgb[2] >> 4)
        acc = bins.get(key)
        if acc is None:
            bins[key] = acc = [0.0, 0.0, 0.0, 0]
        acc[0] += LIN[rgb[0]]*n; acc[1] += LIN[rgb[1]]*n; acc[2] += LIN[rgb[2]]*n; acc[3] += n
    return Counter({(_l2s(a[0]/a[3]), _l2s(a[1]/a[3]), _l2s(a[2]/a[3])): a[3] for a in bins.values()})

def kmeans_lab(counts, k, iters=10, seed=20260101):
    """Deterministic k-means++ in CIELAB. Returns <=k centroid RGB colors."""
    items = [(rgb_to_lab(c), n) for c, n in counts.items()]
    if len(items) <= k:
        return [lab_to_rgb(c) for c, _ in items]
    rng = random.Random(seed)
    cents = [max(items, key=lambda t: t[1])[0]]  # seed with the most-used color
    for _ in range(k - 1):
        best, bd = None, -1.0
        for lab, n in items:
            d = min(dE(lab, c) for c in cents) ** 2 * n
            if d > bd:
                bd, best = d, lab
        cents.append(best)
    assign = [0] * len(items)
    for _ in range(iters):
        for i, (lab, _) in enumerate(items):
            assign[i] = min(range(len(cents)), key=lambda j, l=lab: dE(l, cents[j]))
        new = []
        for j in range(len(cents)):
            acc = [0.0, 0.0, 0.0]; den = 0
            for i, (lab, n) in enumerate(items):
                if assign[i] == j:
                    acc[0] += lab[0]*n; acc[1] += lab[1]*n; acc[2] += lab[2]*n; den += n
            new.append(tuple(v/den for v in acc) if den else cents[j])
        cents = new
    return [lab_to_rgb(c) for c in cents]

def load_palette(name_or_path):
    """Built-in ('generic'|'perler') or a CSV with code,name,hex columns."""
    if name_or_path in (None, 'generic'):
        return None, 'generic'
    path = Path(name_or_path) if name_or_path.endswith('.csv') else \
        Path(__file__).resolve().parent.parent / 'references' / 'palettes' / f'{name_or_path}.csv'
    pal = []
    with open(path, newline='', encoding='utf-8-sig') as f:
        for row in csv.reader(l for l in f if not l.lstrip().startswith('#')):
            if not row or row[0].strip().lower() == 'code':
                continue
            code, nm, hexv = (row + ['', '', ''])[:3]
            hexv = hexv.strip()
            if not hexv.startswith('#') or len(hexv) != 7:
                continue
            pal.append((tuple(int(hexv[i:i+2], 16) for i in (1, 3, 5)), code.strip(), nm.strip()))
    if not pal:
        raise SystemExit(f'palette file has no valid rows: {path}')
    if len({p[1] for p in pal}) != len(pal):
        raise SystemExit(f'palette file has duplicate codes: {path}')
    return pal, path.stem

BAYER4 = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
DITHER_STRENGTH = 9.0  # in dE76-like Lab units

def perturb(lab, x, y):
    t = (BAYER4[y % 4][x % 4] / 16.0 - 0.5) * DITHER_STRENGTH
    return (lab[0] + t, lab[1] + t * .4, lab[2] + t * .4)

def assign_colors(cells, gw, gh, palette, dither):
    """Map every occupied cell to a final palette color (or None)."""
    if dither == 'bayer':
        cache = {}
        def pick(rgb, x, y):
            key = (rgb, x % 4, y % 4)
            got = cache.get(key)
            if got is None:
                got = cache[key] = min(palette, key=lambda p: dE(perturb(rgb_to_lab(rgb), x, y), rgb_to_lab(p)))
            return got
        return [pick(c, x, y) if c else None for c, (x, y) in
                zip(cells, ((x, y) for y in range(gh) for x in range(gw)))]
    table = {rgb: min(palette, key=lambda p: dE(rgb_to_lab(rgb), rgb_to_lab(p))) for rgb in set(c for c in cells if c)}
    return [table[c] if c else None for c in cells]

def prune_rare(finals, palette, max_colors, min_count):
    """Iteratively remap the least-used color into its nearest neighbor until the
    palette fits max_colors and every surviving color has >= min_count beads."""
    labs = [rgb_to_lab(p) for p in palette]
    idx = {p: i for i, p in enumerate(palette)}
    cur = [idx[c] if c is not None else -1 for c in finals]
    while True:
        counts = Counter(i for i in cur if i >= 0)
        if len(counts) <= 1:
            break
        victim = None
        if len(counts) > max_colors:
            victim = min(counts, key=lambda i: (counts[i], i))
        elif min_count and counts[min(counts, key=lambda i: (counts[i], i))] < min_count and len(counts) > 3:
            victim = min(counts, key=lambda i: (counts[i], i))
        else:
            break
        tgt = min((i for i in counts if i != victim), key=lambda i, v=victim: dE(labs[victim], labs[i]))
        cur = [tgt if i == victim else i for i in cur]
    keep = sorted(counts)
    remap = {old: palette[old] for old in keep}
    return [remap[i] if i >= 0 else None for i in cur]

def rescue_details(finals, sources, full_palette, thresh=18.0, max_extra=6):
    """Detail rescue: cells still far from their source color after palette
    pruning get re-mapped to their true nearest color in the FULL brand palette.
    Small detail colors (eyes, blush, marks) survive this way even when they
    were pruned from the main palette. Returns (finals, rescued_cells, added_colors)."""
    lab = {}
    def L(c):
        if c not in lab:
            lab[c] = rgb_to_lab(c)
        return lab[c]
    picks = {}
    usage = Counter()
    for i, (f, s) in enumerate(zip(finals, sources)):
        if f is None or s is None:
            continue
        err = dE(L(f), L(s))
        if err <= thresh:
            continue
        best = min(full_palette, key=lambda p: dE(L(p), L(s)))
        if dE(L(best), L(s)) < err - 4:  # only when clearly better
            picks[i] = best
            usage[best] += 1
    keep = {c for c, _ in usage.most_common(max_extra)}
    out = [picks.get(i, f) if i in picks and picks[i] in keep else f
           for i, f in enumerate(finals)]
    return out, len(picks), len(keep & set(usage))

def rescue_generic(finals, sources, thresh=18.0, min_use=3, max_extra=6):
    """Generic-mode twin of rescue_details. k-means may deny a small recurring
    color (eye pupils, a mark) a cluster of its own. Cells still far from their
    source color get that exact color back - but only where it recurs in at
    least min_use cells, because a one-off shade is noise, not a feature.
    Returns (finals, rescued_cells, added_colors)."""
    lab = {}
    def L(c):
        if c not in lab:
            lab[c] = rgb_to_lab(c)
        return lab[c]
    picks = {}
    usage = Counter()
    for i, (f, src) in enumerate(zip(finals, sources)):
        if f is None or src is None:
            continue
        if dE(L(f), L(src)) > thresh:
            picks[i] = src
            usage[src] += 1
    keep = {c for c, n in usage.most_common(max_extra) if n >= min_use}
    out = [picks[i] if (i in picks and picks[i] in keep) else f for i, f in enumerate(finals)]
    return out, sum(1 for i in picks if picks[i] in keep), len(keep)

# ---------------- edge cleanup (unchanged behavior) ----------------
def clean_edge_points(points, width, height):
    """Remove only isolated cells and one-cell spurs from the final bead grid."""
    occupied = set(points)
    remove = set()
    offsets8 = tuple((dx, dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dx, dy) != (0, 0))
    offsets4 = ((1, 0), (-1, 0), (0, 1), (0, -1))

    def neighbors(point, offsets):
        x, y = point
        return [(x+dx, y+dy) for dx, dy in offsets
                if 0 <= x+dx < width and 0 <= y+dy < height and (x+dx, y+dy) in occupied]

    for point in occupied:
        n8 = neighbors(point, offsets8)
        n4 = neighbors(point, offsets4)
        if not n8:
            remove.add(point); continue
        if not n4 and len(n8) <= 2:
            remove.add(point); continue
        if len(n4) == 1 and len(n8) <= 3:
            anchor = n4[0]
            if len(neighbors(anchor, offsets8)) >= 5:
                remove.add(point)
    return occupied - remove, len(remove)

# ---------------- analysis ----------------
def similarity_report(finals, sources):
    """Per-cell dE76 between the chosen bead color and the source average color.
    NOTE: self-referential - a coarse grid averages its own reference, so this
    measures quantization error only. Use fidelity_report() for true likeness."""
    ds = sorted(dE(rgb_to_lab(f), rgb_to_lab(s)) for f, s in zip(finals, sources) if f and s)
    if not ds:
        return None
    n = len(ds)
    return {'mean': sum(ds)/n, 'p95': ds[int(.95*(n-1))], 'over15': sum(1 for d in ds if d > 15)/n*100}

def fidelity_report(finals, gw, gh, src):
    """True likeness vs the ORIGINAL image at a fixed reference size: render the
    finished bead face (each cell = flat color) and compare it point-by-point
    with the source. Unlike similarity_report this cannot be gamed by a coarse
    grid - lost detail shows up as error. Cells empty in the pattern but
    non-transparent in the source count as error too.
    Returns mean dE76 and the share of reference points with dE > 15."""
    ref_w = 256
    w, h = src.size
    rw, rh = (ref_w, max(1, round(ref_w*h/w))) if w >= h else (max(1, round(ref_w*w/h)), ref_w)
    ref = src.convert('RGBA').resize((rw, rh), Image.Resampling.BOX)
    rp = ref.load()
    tot = n = 0
    over = 0
    for y in range(rh):
        gy = min(gh-1, y*gh//rh)
        for x in range(rw):
            gx = min(gw-1, x*gw//rw)
            r, g, b, al = rp[x, y]
            if al < 90:
                continue                      # background: not part of the likeness
            f = finals[gy*gw+gx]
            n += 1
            if f is None:
                tot += 40.0; over += 1         # subject pixel dropped entirely
                continue
            d = dE(rgb_to_lab(f), rgb_to_lab((r, g, b)))
            tot += d
            if d > 15:
                over += 1
    if not n:
        return None
    return {'mean': tot/n, 'over15': over/n*100}

# ---------------- structural fidelity ----------------
# Color-difference averages cannot see a missing eye: a few grey cells where an
# eye used to be barely move any mean. Structural fidelity asks the opposite
# question - do the picture's KEY FEATURES still exist as shapes on the grid?

KEY_FEATURE_REL = 0.15   # below this share of the largest feature it is detail, not structure

def find_key_features(src, max_features=12):
    """Locate the source's key features: compact blobs of a color that contrasts
    strongly with their surroundings (eyes, noses, flowers, logos, marks).
    The whole-subject blob is dropped, then everything smaller than
    KEY_FEATURE_REL of the largest remaining blob - edge fragments and the gaps
    between features, which no grid shows as shapes.
    Returns (feats, (rw, rh)); each feat carries its reference pixels as
    (x, y, Lab) so survival is tested against the true source color there."""
    ref_w = 256
    w, h = src.size
    rw, rh = (ref_w, max(1, round(ref_w*h/w))) if w >= h else (max(1, round(ref_w*w/h)), ref_w)
    im = src.convert('RGBA').resize((rw, rh), Image.Resampling.BOX)
    px = im.load()
    blur = im.convert('RGB').filter(ImageFilter.GaussianBlur(max(2, rw // 40)))
    bp = blur.load()
    mask = [[False]*rw for _ in range(rh)]
    visible = 0
    for y in range(rh):
        for x in range(rw):
            if px[x, y][3] > 128:
                visible += 1
                if dE(rgb_to_lab(px[x, y][:3]), rgb_to_lab(bp[x, y])) > 25:
                    mask[y][x] = True
    # Opening (two erosions): drops lines up to ~4 px wide - outlines and the
    # edges between flat areas - and keeps the cores of blobs. Without it a
    # connected outline swallows every feature it touches into one blob that
    # "survives" at any grid size. The outline itself has its own criterion.
    def erode(mk):
        return [[mk[y][x] and 0 < x < rw-1 and 0 < y < rh-1
                 and mk[y-1][x] and mk[y+1][x] and mk[y][x-1] and mk[y][x+1]
                 for x in range(rw)] for y in range(rh)]
    mask = erode(erode(mask))
    seen = [[False]*rw for _ in range(rh)]
    feats = []
    for y in range(rh):
        for x in range(rw):
            if mask[y][x] and not seen[y][x]:
                stack = [(x, y)]; seen[y][x] = True; pts = []
                while stack:
                    cx, cy = stack.pop(); pts.append((cx, cy))
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = cx+dx, cy+dy
                        if 0 <= nx < rw and 0 <= ny < rh and mask[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True; stack.append((nx, ny))
                if 8 <= len(pts) <= visible // 4:          # not a speck, not the whole subject
                    feats.append({'area': len(pts),
                                  'cx': sum(q[0] for q in pts)/len(pts),
                                  'cy': sum(q[1] for q in pts)/len(pts),
                                  'px': [(a, b, rgb_to_lab(px[a, b][:3])) for (a, b) in pts]})
    feats.sort(key=lambda f: -f['area'])
    if feats:
        feats = [f for f in feats if f['area'] >= feats[0]['area'] * KEY_FEATURE_REL]
    return feats[:max_features], (rw, rh)

def structure_report(finals, gw, gh, feats, ref_size, min_cells=3):
    """Area-weighted share of key features that survive as shapes. A feature
    survives when >= min_cells grid cells inside its footprint carry a color
    within 15 dE of the source color there - the same tolerance the outlier
    share uses. Returns (survival 0..1, lost) with lost = [(cx, cy, area, cells)]."""
    rw, rh = ref_size
    total = sum(f['area'] for f in feats)
    if not total:
        return 1.0, []
    alive = 0
    lost = []
    for f in feats:
        hit = set()
        for (x, y, l) in f['px']:
            gx, gy = min(gw-1, x*gw//rw), min(gh-1, y*gh//rh)
            c = finals[gy*gw+gx]
            if c is not None and dE(rgb_to_lab(c), l) < 15:
                hit.add((gx, gy))
        if len(hit) >= min_cells:
            alive += f['area']
        else:
            lost.append((round(f['cx']), round(f['cy']), f['area'], len(hit)))
    return alive/total, lost

def articulation_points(points, width, height):
    """Cells whose removal disconnects the occupied region (8-connectivity).
    These are fragile 1-cell-wide bridges after ironing."""
    occ = set(points)
    seen, arts = set(), []
    adj = lambda p: [(p[0]+dx, p[1]+dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                     if (dx, dy) != (0, 0) and (p[0]+dx, p[1]+dy) in occ]
    for root in occ:
        if root in seen:
            continue
        # iterative Tarjan low-link
        disc, low, parent, stack, order = {}, {}, {}, [], 0
        stack.append((root, iter(adj(root))))
        disc[root] = low[root] = order; order += 1; seen.add(root)
        root_children = 0
        while stack:
            node, it = stack[-1]
            advanced = False
            for nb in it:
                if nb not in disc:
                    parent[nb] = node
                    disc[nb] = low[nb] = order; order += 1; seen.add(nb)
                    if node == root:
                        root_children += 1
                    stack.append((nb, iter(adj(nb))))
                    advanced = True
                    break
                elif nb != parent.get(node):
                    low[node] = min(low[node], disc[nb])
            if not advanced:
                stack.pop()
                if stack:
                    p = stack[-1][0]
                    low[p] = min(low[p], low[node])
                    if p != root and low[node] >= disc[p]:
                        arts.append(p)
        if root_children >= 2:
            arts.append(root)
    return sorted(set(arts))

# ---------------- enhancement ----------------
def enhance(rgb, contrast, saturation):
    gray = lum(rgb)
    scaled = [gray + (c - gray) * saturation for c in rgb]
    curved = [((v/255 - .5) * contrast + .5) * 255 for v in scaled]
    return tuple(int(round(min(255.0, max(0.0, v)))) for v in curved)

# ---------------- rendering ----------------
SYMBOLS = '123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
FONT_PATH = '/System/Library/Fonts/Supplemental/Arial Unicode.ttf'

def font(size):
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except OSError:
        return ImageFont.load_default()

def dashed_line(d, p1, p2, fill, width=2, on=6, off=4):
    x1, y1 = p1; x2, y2 = p2
    length = math.hypot(x2-x1, y2-y1)
    if length == 0:
        return
    dx, dy = (x2-x1)/length, (y2-y1)/length
    t = 0.0
    while t < length:
        e = min(t+on, length)
        d.line((x1+dx*t, y1+dy*t, x1+dx*e, y1+dy*e), fill=fill, width=width)
        t = e + off

def render_sheet(a, grid, gw, gh, palette, counts, names):
    cell = max(22, min(46, 2600 // max(gw, gh)))
    left, top, legend = 92, 165, 590
    gpw, gph = gw*cell, gh*cell
    legend_bottom = top + 64 + len(palette)*100 + 130
    sheet = Image.new('RGB', (left+gpw+legend+70, max(top+gph+95, legend_bottom, 1200)), 'white')
    d = ImageDraw.Draw(sheet)
    ft, fs, fc, fl, fh = font(44), font(23), font(max(11, cell//2-3)), font(20), font(29)
    phys = f'实物约 {gw*a.bead_size/10:.1f}×{gh*a.bead_size/10:.1f} cm（{a.bead_size:g}mm 豆）'
    d.text((left, 24), f'{a.title} {gw}×{gh}', font=ft, fill='black')
    d.text((left, 88), f'白色格为空位；按编号放置右侧对应颜色。{phys}', font=fs, fill=(50, 50, 50))
    sym = {c: SYMBOLS[i] for i, c in enumerate(palette)}
    for y in range(gh):
        for x in range(gw):
            c = grid[y*gw+x]
            x0, y0 = left+x*cell, top+y*cell
            d.rectangle((x0, y0, x0+cell, y0+cell), fill='white' if c is None else c)
            if c is not None:
                s = sym[c]; bb = d.textbbox((0, 0), s, font=fc)
                d.text((x0+(cell-bb[2]+bb[0])/2, y0+(cell-bb[3]+bb[1])/2-1), s, font=fc,
                       fill='white' if lum(c) < 115 else 'black')
    # board section guides
    if a.board_lines:
        for i in range(a.board_lines, gw, a.board_lines):
            dashed_line(d, (left+i*cell, top), (left+i*cell, top+gph), (170, 70, 70))
        for j in range(a.board_lines, gh, a.board_lines):
            dashed_line(d, (left, top+j*cell), (left+gpw, top+j*cell), (170, 70, 70))
    # ruler: border > every 10 > every 5 > plain
    for i in range(gw+1):
        lw = 4 if i in (0, gw) else (3 if i % 10 == 0 else (2 if i % 5 == 0 else 1))
        col = (45, 45, 45) if lw >= 3 else ((120, 120, 120) if lw == 2 else (200, 200, 200))
        d.line((left+i*cell, top, left+i*cell, top+gph), fill=col, width=lw)
    for j in range(gh+1):
        lw = 4 if j in (0, gh) else (3 if j % 10 == 0 else (2 if j % 5 == 0 else 1))
        col = (45, 45, 45) if lw >= 3 else ((120, 120, 120) if lw == 2 else (200, 200, 200))
        d.line((left, top+j*cell, left+gpw, top+j*cell), fill=col, width=lw)
    # center arrows (cross-stitch convention)
    cx, cy = left+gpw//2, top+gph//2
    d.polygon([(cx-9, top-34), (cx+9, top-34), (cx, top-12)], fill=(30, 30, 30))
    d.polygon([(left-34, cy-9), (left-34, cy+9), (left-12, cy)], fill=(30, 30, 30))
    # legend
    lx, ly = left+gpw+48, top
    pal_name = a.palette_name
    d.text((lx, ly), f'颜色表（{pal_name}）', font=fh, fill='black'); ly += 64
    total = sum(counts.values())
    for i, c in enumerate(palette):
        yy = ly+i*100
        d.rectangle((lx, yy, lx+62, yy+62), fill=c, outline='black', width=3)
        d.text((lx+82, yy), f'编号 {SYMBOLS[i]}', font=fl, fill='black')
        sub = names.get(c) or f'#{c[0]:02X}{c[1]:02X}{c[2]:02X}'
        d.text((lx+82, yy+31), f'{sub} × {counts[c]}', font=fl, fill=(45, 45, 45))
    yy = ly+len(palette)*100+18
    d.text((lx, yy), f'总豆数 {total} ／ 空格 {gw*gh-total}', font=fl, fill='black')
    d.text((lx, yy+31), phys, font=fl, fill=(45, 45, 45))
    return sheet

def render_preview(finals, gw, gh, path):
    """Round-bead simulation: what the ironed piece will actually look like."""
    cell = 16
    img = Image.new('RGB', (gw*cell+16, gh*cell+16), (238, 238, 238))
    d = ImageDraw.Draw(img)
    for y in range(gh):
        for x in range(gw):
            c = finals[y*gw+x]
            cx, cy = 8+x*cell+cell//2, 8+y*cell+cell//2
            if c is None:
                d.ellipse((cx-2, cy-2, cx+2, cy+2), fill=(214, 214, 214))
                continue
            r = cell*42//100
            d.ellipse((cx-r, cy-r, cx+r, cy+r), fill=c, outline=darken(c, .78), width=2)
            hr = cell*16//100
            d.ellipse((cx-hr, cy-hr, cx+hr, cy+hr), fill=darken(c, .55))
    img.save(path, optimize=True)

def render_shopping_list(path, palette, counts, codes, pcodes, pnames):
    """Purchasing list CSV (Excel-friendly: UTF-8 BOM, semicolon-free)."""
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(['编号', '色号', '颜色名', 'HEX', '数量'])
        for c in palette:
            w.writerow([codes[c], pcodes.get(c, ''), pnames.get(c, ''),
                        f'#{c[0]:02X}{c[1]:02X}{c[2]:02X}', counts[c]])
        w.writerow(['', '', '', '总计', sum(counts.values())])

HTML_TMPL = '''<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>@@TITLE@@</title><style>
:root{--cell:20px}*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,"PingFang SC",sans-serif;background:#26262b;color:#e8e8e8;display:flex;height:100vh}
#side{width:300px;min-width:300px;background:#1c1c20;padding:16px;overflow-y:auto}
#side h1{font-size:18px;margin:0 0 4px}#meta{font-size:12px;color:#9a9aa2;margin-bottom:12px;line-height:1.7}
#bar{height:10px;background:#3a3a42;border-radius:5px;overflow:hidden;margin:8px 0}
#barin{height:100%;width:0%;background:#4caf7d;transition:width .15s}
.lg{display:flex;align-items:center;gap:8px;padding:5px 6px;border-radius:6px;margin:2px 0;font-size:13px}
.lg:hover{background:#2a2a31}.lg .sw{width:22px;height:22px;border-radius:4px;border:1px solid #0006;flex:none}
.lg .nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lg .ct{color:#9a9aa2;font-variant-numeric:tabular-nums}.lg.ok{opacity:.4}
button{background:#3a3a42;color:#e8e8e8;border:0;border-radius:6px;padding:6px 10px;margin:4px 4px 0 0;font-size:12px;cursor:pointer}
#board{flex:1;overflow:auto;display:flex;align-items:center;justify-content:center;padding:20px}
#grid{display:grid;grid-template-columns:repeat(var(--cols),var(--cell));background:#fff;box-shadow:0 4px 24px #0008}
.c{width:var(--cell);height:var(--cell);border:1px solid #0002;display:flex;align-items:center;justify-content:center;
font-size:calc(var(--cell)*.5);font-weight:600;cursor:pointer;user-select:none;position:relative}
.c.e{background:#fff}.c.z{opacity:.30}
.c.z::before,.c.z::after{content:'';position:absolute;left:12%;right:12%;top:47%;height:2px;background:#c0392b;border-radius:1px}
.c.z::before{transform:rotate(45deg)}.c.z::after{transform:rotate(-45deg)}
#grid.nosym .c{color:transparent}
</style></head><body>
<div id="side"><h1>@@TITLE@@</h1><div id="meta"></div>
<div id="bar"><div id="barin"></div></div><div id="pct" style="font-size:13px;margin-bottom:10px"></div>
<div id="legend"></div>
<button onclick="clr()">清除进度</button><button onclick="tog()">显示/隐藏符号</button>
<button onclick="zoom(-2)">−</button><button onclick="zoom(2)">＋</button>
</div><div id="board"><div id="grid"></div></div>
<script>
const D=@@DATA@@,G=document.getElementById('grid');
document.documentElement.style.setProperty('--cols',D.gw);
const K='bead-'+D.key, hex={}, fg={};
D.legend.forEach(l=>{hex[l.s]=l.hex;fg[l.s]=l.fg});
let done=new Set(JSON.parse(localStorage.getItem(K)||'[]'));
D.cells.forEach((s,i)=>{
  const el=document.createElement('div');
  el.className='c'+(s?'':' e')+(done.has(i)?' z':'');
  if(s){el.style.background=hex[s];el.style.color=fg[s];el.textContent=s}
  el.onclick=()=>{if(!s)return;done.has(i)?done.delete(i):done.add(i);
    el.classList.toggle('z');localStorage.setItem(K,JSON.stringify([...done]));upd()};
  G.appendChild(el)});
const LEG=document.getElementById('legend');
D.legend.forEach(l=>{
  const r=document.createElement('div');r.className='lg';r.dataset.s=l.s;
  r.innerHTML=`<div class="sw" style="background:${l.hex}"></div>
  <div class="nm">${l.s} ${l.code?'· '+l.code+' ':''}${l.name||''}</div><div class="ct"></div>`;
  LEG.appendChild(r)});
function upd(){
  const t={};let p=0;
  D.cells.forEach((s,i)=>{if(s){t[s]=(t[s]||0)+(done.has(i)?1:0);if(done.has(i))p++}});
  document.getElementById('barin').style.width=(100*p/D.total)+'%';
  document.getElementById('pct').textContent=`已摆 ${p} / ${D.total} 颗（${(100*p/D.total).toFixed(1)}%）`;
  document.querySelectorAll('.lg').forEach(r=>{
    const s=r.dataset.s,n=D.legend.find(l=>l.s===s).n;
    r.querySelector('.ct').textContent=`${t[s]||0}/${n}`;
    r.classList.toggle('ok',(t[s]||0)>=n)});
}
function clr(){done.clear();localStorage.removeItem(K);
  document.querySelectorAll('.c.z').forEach(e=>e.classList.remove('z'));upd()}
function tog(){G.classList.toggle('nosym')}
function zoom(d){const c=Math.min(48,Math.max(8,parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--cell'))+d));
  document.documentElement.style.setProperty('--cell',c+'px')}
document.getElementById('meta').innerHTML=D.meta;
upd();
</script></body></html>'''

def render_html(path, finals, gw, gh, palette, counts, codes, pcodes, pnames, a, total):
    """Self-contained interactive placement view: put the board next to the
    screen, click cells as you place beads; progress persists via localStorage."""
    data = {
        'gw': gw, 'gh': gh, 'total': total,
        'key': f"{a.title}-{gw}x{gh}-{total}",
        'meta': (f"{gw}×{gh} · 实物约 {gw*a.bead_size/10:.1f}×{gh*a.bead_size/10:.1f} cm"
                 f"（{a.bead_size:g}mm 豆）· {a.palette_name} · 共 {total} 颗"
                 "<br>点击格子标记已摆放，进度自动保存在本机。"),
        'cells': [codes[c] if c else '' for c in finals],
        'legend': [{'s': codes[c], 'hex': f'#{c[0]:02X}{c[1]:02X}{c[2]:02X}',
                    'fg': '#fff' if lum(c) < 115 else '#111',
                    'code': pcodes.get(c, ''), 'name': pnames.get(c, ''), 'n': counts[c]}
                   for c in palette],
    }
    title = (a.title.replace('&', '&amp;').replace('<', '&lt;')
             .replace('>', '&gt;').replace('"', '&quot;'))
    doc = (HTML_TMPL.replace('@@TITLE@@', title)
           .replace('@@DATA@@', json.dumps(data, ensure_ascii=False)))
    path.write_text(doc, encoding='utf-8')

STRUCT_MIN = 0.9      # area-weighted share of key features that must survive

def sample_cells(src, gw, gh, resample='auto', sharpen=-1, strip=True):
    """Cell colours exactly as the pattern will see them: NEAREST or area
    averaging, then the pre-sharpen that keeps thin outlines through cell
    averaging. Returns (sources, cells, mode, sharpen); `sources` is the
    unsharpened reference used for likeness and detail rescue. `strip` empties
    a light border-connected background (a white canvas around a motif); it is
    off when the user explicitly asked to keep the whole frame."""
    mode_r = resample if resample != 'auto' else choose_resample(src, gw, gh)
    sh = sharpen if sharpen >= 0 else (60 if mode_r == 'area' else 0)
    pick = cells_nearest if mode_r == 'nearest' else cells_area
    sources = pick(src, gw, gh, strip)
    cells = sources
    if sh > 0:
        r, g, b, al = src.split()
        lit = Image.merge('RGB', (r, g, b)).filter(ImageFilter.UnsharpMask(2, sh, 2))
        nr, ng, nb = lit.split()
        sharpened = Image.merge('RGBA', (nr, ng, nb, al))
        cells = pick(sharpened, gw, gh, strip)
    return sources, cells, mode_r, sh


def quantize_cells(work, sources, gw, gh, brand, colors, min_count, dither):
    """Palette assignment, pruning and detail rescue. Shared by the size
    advisor and the real run, so the trade-off table describes exactly what
    the chosen size will produce. Returns (finals, rescued, added)."""
    if brand:
        palette = [p[0] for p in brand]
        finals = assign_colors(work, gw, gh, palette, dither)
        finals = prune_rare(finals, palette, colors, min_count)
        finals, rescued, added = rescue_details(finals, sources, palette)
    else:
        uniq = unique_colors(work)
        palette = kmeans_lab(uniq, min(colors, len(uniq)))
        finals = assign_colors(work, gw, gh, palette, dither)
        rescued = added = 0
        if min_count:
            finals = prune_rare(finals, palette, len(palette), min_count)
        if dither == 'none':
            finals, rescued, added = rescue_generic(finals, sources)
    return finals, rescued, added


def size_tradeoff(src, a, brand=None, verbose=False):
    """Diagnose the source, generate every board-aligned candidate, measure it
    three ways and recommend. Returns (long_edge, summary); long_edge None means
    the source maps 1:1. Candidates go through the same resampling, sharpening,
    palette, pruning and rescue as the real run (flags taken from `a`).

    Three independent requirements, each with one physical meaning:
      color     over15 <= 8%    - share of the source that ends up badly off-color
      structure survival >= 90% - key features (eyes, flowers, marks) still exist
                                 as >= 3-cell shapes, weighted by prominence
      outline   width >= 1 cell - a line thinner than a cell cannot be continuous
    Structure and outline are hard requirements whenever some size can meet them;
    color is best effort, because a palette that lacks the hues is not fixed by
    adding grid cells."""
    advisor_line, kind, value = size_advisor(src)
    if kind == 'native':
        msg = f'small source {src.size[0]}x{src.size[1]}px -> native 1:1 mapping (lossless)'
        if verbose:
            print(f'SIZE {msg}')
        return None, msg
    m = measure_detail(src)
    feats, ref_size = find_key_features(src)
    pal_label = '品牌色板' if brand else '通用色板'
    bead_size = a.bead_size
    rows = []
    for L in BOARD_SIZES:
        gw2, gh2 = _grid_for_long(src, L)
        sourcesL, cellsL, _, _ = sample_cells(src, gw2, gh2, a.resample, a.sharpen, getattr(a, 'strip', True))
        workL = [enhance(c, a.contrast, a.saturation) if c else None for c in cellsL]
        if not any(workL):
            continue
        finL, _, _ = quantize_cells(workL, sourcesL, gw2, gh2, brand, a.colors, a.min_count, a.dither)
        fL = fidelity_report(finL, gw2, gh2, src)
        sL, lost = structure_report(finL, gw2, gh2, feats, ref_size)
        rows.append({'L': L, 'gw': gw2, 'gh': gh2, 'beads': sum(1 for c in finL if c),
                     'mean': fL['mean'], 'over15': fL['over15'], 'surv': sL, 'lost': lost,
                     'outline_ok': m['outline_px'] <= 0 or m['outline_px'] * L >= 1.0})
    if not rows:
        return value, 'empty source'
    first, last = rows[0], rows[-1]
    pass_color = [r for r in rows if r['over15'] <= 8.0]
    pass_struct = [r for r in rows if r['surv'] >= STRUCT_MIN]
    outline_row = next((r for r in rows if r['outline_ok']), None)
    need = [pass_struct[0]['L']] if (feats and pass_struct) else []
    if outline_row:
        need.append(outline_row['L'])
    struct_min = max(need) if need else None
    full = [r for r in pass_color if r['surv'] >= STRUCT_MIN and r['outline_ok']]
    # Does size help color? Judged per doubling of beads, so 3 points for 13x
    # the beads reads as a palette problem, not a resolution problem.
    span = first['over15'] - last['over15']
    doublings = max(1e-6, math.log2(max(1, last['beads']) / max(1, first['beads'])))
    size_helps = span >= 3.0 and span / doublings >= 2.0
    limit = None
    if full:
        rec = full[0]['L']
    elif pass_color:
        rec = struct_min                 # color passes somewhere; structure needs more
        limit = 'color'
    elif size_helps:
        rec = last['L']                  # color never reaches target, but size keeps helping
        limit = 'size'
    elif struct_min is not None and struct_min > first['L']:
        rec = struct_min                 # size does not help color; still keep the features
        limit = 'color'
    else:
        rec = first['L']                 # palette is the bottleneck
        limit = 'palette'
    # Step up when a larger size within 2x the beads still removes a clear
    # share of outliers: likeness comes first, and this gain is cheap.
    idx = next(i for i, r in enumerate(rows) if r['L'] == rec)
    cur = rows[idx]
    cheaper = [r for r in rows[idx+1:] if r['beads'] <= cur['beads'] * 2.0]
    if cheaper:
        best = min(cheaper, key=lambda r: r['over15'])
        if cur['over15'] - best['over15'] >= 3.0:
            rec = best['L']
    idx = next(i for i, r in enumerate(rows) if r['L'] == rec)
    rec_row = rows[idx]
    grade = '优' if rec_row['over15'] <= 4 else ('良' if rec_row['over15'] <= 8 else '受限')
    outline_txt = '' if m['outline_px'] <= 0 else ('，描边连续' if rec_row['outline_ok'] else '，描边断续')
    summary = (f'{rec} 格（{rec_row["gw"]}x{rec_row["gh"]}，{rec_row["beads"]} 颗豆；颜色 {grade}，超差 '
               f'{rec_row["over15"]:.1f}%，关键特征存活 {rec_row["surv"]:.0%}{outline_txt}）')
    if verbose:
        print('SIZE 源图诊断:')
        print(f'  描边宽度 {m["outline_px"]*100:.2f}%（占主体）｜颜色特征 {m["features"]} 个，'
              f'中位尺寸 {m["feature_px"]*100:.2f}%｜纹理密度 {m["complexity"]:.2f}')
        if m['outline_px'] > 0:
            need_cells = math.ceil(1/m['outline_px'])
            if outline_row is None:
                print(f'  描边太细（要 {need_cells} 格才连续），最大规格 {last["L"]} 格也画不连续')
            else:
                print(f'  描边要连续：至少 {need_cells} 格')
        if feats:
            print(f'  关键特征 {len(feats)} 个（面积降序）: {[f["area"] for f in feats]}')
        elif not pass_struct:
            print('  关键特征在任何规格都保不住（多半是色板缺色，加格无效）')
        if not feats:
            print('  关键特征: 无（平滑内容，只看颜色）')
        print(f'SIZE 豆板权衡表（实测，{pal_label}）:')
        print(f'  {"规格":>4s} {"格子":>9s} {"实物":>11s} {"豆数":>6s} {"平均色差":>8s} {"超差点":>7s} {"特征存活":>8s} {"描边":>4s}')
        for r in rows:
            flag = '   <- 推荐' if r['L'] == rec else ''
            ot = '-' if m['outline_px'] <= 0 else ('连续' if r['outline_ok'] else '断续')
            print(f'  {r["L"]:4d} {r["gw"]:4d}x{r["gh"]:<4d} {r["gw"]*bead_size/10:4.1f}x{r["gh"]*bead_size/10:4.1f}cm '
                  f'{r["beads"]:6d} {r["mean"]:8.1f} {r["over15"]:6.1f}% {r["surv"]:8.0%} {ot:>4s}{flag}')
        print(f'SIZE_FIDELITY 推荐 {summary}')
        if idx > 0:
            sm = rows[idx-1]
            why = []
            if sm['surv'] < STRUCT_MIN:
                why.append(f'丢失 {len(sm["lost"])} 个关键特征')
            if not sm['outline_ok']:
                why.append('描边断续')
            if sm['over15'] > 8.0:
                why.append(f'超差 {sm["over15"]:.0f}%')
            if why:
                print(f'SIZE_FIDELITY 为什么不选再小一档（{sm["L"]} 格，{sm["beads"]} 颗豆）：' + '，'.join(why))
        if limit == 'palette':
            print(f'SIZE_FIDELITY 说明：加格没有用（29 格超差 {first["over15"]:.1f}% -> {last["L"]} 格 {last["over15"]:.1f}%，'
                  f'豆子却要 {last["beads"] / max(1, first["beads"]):.0f} 倍）—— 瓶颈是色板覆盖不到这张图的颜色。'
                  f'优先换 200+ 色的色板（如 MARD / Artkal）或增加 --colors，不要靠加格硬堆豆子。')
        elif limit == 'size':
            print(f'SIZE_FIDELITY 说明：颜色在任何规格都到不了目标，但加格仍有效（{last["L"]} 格超差 {last["over15"]:.1f}%，'
                  f'{last["beads"]} 颗豆）—— 想要更像就按你愿意拼的最大规格来选。')
        elif limit == 'color':
            gain = rec_row['over15'] - last['over15']
            if last['L'] > rec and gain >= 3.0:
                print(f'SIZE_FIDELITY 说明：这一格数是为了保住关键特征和描边；颜色仍不够像（超差 {rec_row["over15"]:.1f}%），'
                      f'再加格还有效（{last["L"]} 格 {last["over15"]:.1f}%，{last["beads"]} 颗豆）。')
            else:
                print(f'SIZE_FIDELITY 说明：这一格数是为了保住关键特征和描边；颜色仍不够像（超差 {rec_row["over15"]:.1f}%），'
                      f'加格已无明显收益 —— 瓶颈在色数或色板，优先加 --colors / 换色板。')
        elif rec_row['over15'] > 4 and last['L'] > rec:
            gain = rec_row['over15'] - last['over15']
            if gain < 2.0:
                print(f'SIZE_FIDELITY 说明：再加格收益很小（{last["L"]} 格超差也只到 {last["over15"]:.1f}%，'
                      f'却要 {last["beads"]} 颗豆）—— 想要颜色更准，优先加 --colors / 换色板。')
            else:
                what = '细节多' if m['complexity'] >= 0.3 else '轮廓和渐变还可以更细'
                print(f'SIZE_FIDELITY 说明：这张图{what}，加格仍然有效（{last["L"]} 格超差 {last["over15"]:.1f}%，'
                      f'{last["beads"]} 颗豆）—— 想要更像就按你愿意拼的最大规格来选。')
    return rec, summary

# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('input', type=Path); ap.add_argument('output', type=Path)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--grid', type=grid_arg)
    mode.add_argument('--long-edge', type=int)
    mode.add_argument('--physical', type=cm_arg, help='target size in cm, e.g. 15x10')
    ap.add_argument('--fit-board', type=int, metavar='N', help='snap long edge to a multiple of N cells (29 or 52)')
    ap.add_argument('--colors', type=int, default=8, help='1..62')
    ap.add_argument('--palette', default='generic', help='generic | perler | <csv-stem in references/palettes>')
    ap.add_argument('--palette-csv', type=Path, help='custom palette CSV: code,name,hex')
    ap.add_argument('--resample', choices=('auto', 'nearest', 'area'), default='auto')
    ap.add_argument('--dither', choices=('none', 'bayer'), default='none')
    ap.add_argument('--min-count', type=int, default=0, help='merge colors used fewer than N beads into nearest')
    ap.add_argument('--bead-size', type=float, default=5, help='bead pitch in mm (5 standard, 2.6 mini)')
    ap.add_argument('--contrast', type=float, default=1.0, help='S-curve strength, >1 punchier (photos ~1.12)')
    ap.add_argument('--saturation', type=float, default=1.0, help='>1 more colorful (photos ~1.15)')
    ap.add_argument('--sharpen', type=int, default=-1, metavar='PCT',
                    help='unsharp-mask %% before downscaling so outlines survive cell averaging '
                         '(default: auto 60 for area resampling, 0 for pixel art; 0 disables)')
    ap.add_argument('--title', default='拼豆稿纸')
    ap.add_argument('--clean-edges', action='store_true', help='remove isolated cells and one-cell edge spurs')
    ap.add_argument('--board-lines', type=int, default=0, metavar='N', help='dashed guides every N cells (board boundaries)')
    ap.add_argument('--preview', type=Path, help='also render a round-bead simulation to this path')
    ap.add_argument('--shopping-list', type=Path, metavar='CSV', help='also export a purchasing list CSV (Excel-friendly)')
    ap.add_argument('--html', type=Path, help='also export a self-contained interactive placement view (click cells as you place beads)')
    ap.add_argument('--suggest-only', action='store_true', help='print the grid-size evaluation table and exit (no pattern generated)')
    ap.add_argument('--auto-size', action='store_true',
                    help='let the script choose the grid from the measured trade-off (default without any size flag: '
                         'long edge 60 cells, i.e. a 60x60 board, with the trade-off table printed as a report)')
    ap.add_argument('--cutout', choices=('off', 'auto', 'border'), default=None,
                    help='background handling: off = keep the whole frame as beads, a light background '
                         'included (user wants a full panel); no flag = keep the frame but leave a light '
                         'border-connected background empty; auto = cut only when the border is '
                         'near-uniform; border = always cut')
    ap.add_argument('--cutout-tol', type=float, default=14.0, metavar='DE', help='cutout tolerance in dE76 (default 14)')
    a = ap.parse_args()
    if not 1 <= a.colors <= len(SYMBOLS):
        ap.error(f'--colors must be 1..{len(SYMBOLS)}')
    if a.palette_csv and a.palette != 'generic':
        ap.error('use either --palette or --palette-csv, not both')

    try:
        src = Image.open(a.input).convert('RGBA')
    except OSError as e:                     # missing file or not an image
        raise SystemExit(f'cannot read image {a.input}: {e}')
    a.strip = a.cutout != 'off'             # an explicit --cutout off keeps even a white background
    if a.cutout in ('auto', 'border'):     # 'off' is a value, not "no flag"
        W, H = src.size
        sp = src.load()
        transp = sum(1 for y in range(0, H, 8) for x in range(0, W, 8) if sp[x, y][3] < 90) \
                 / (len(range(0, W, 8)) * len(range(0, H, 8)))
        if transp > 0.01:
            print('CUTOUT=skipped (source already has transparency)')
        else:
            how = 'auto' if a.cutout == 'auto' else 'border'
            uniform = border_stats(src)[1] if a.cutout == 'auto' else 1.0
            if uniform < 0.85:
                print(f'CUTOUT=skipped (auto: border not uniform, score {uniform:.2f})')
            else:
                src, kept, restored = cutout_background(src, a.cutout_tol)
                back = f', restored {restored} px of near-background subject parts' if restored else ''
                print(f'CUTOUT={how} removed bg, kept {kept:.1%} of frame{back}')
    brand, a.palette_name = (None, '通用色板')
    if a.palette_csv or a.palette != 'generic':
        pal, name = load_palette(str(a.palette_csv) if a.palette_csv else a.palette)
        brand, a.palette_name = pal, f'{name}色板'

    no_size = a.grid is None and a.long_edge is None and a.physical is None
    default_board = no_size and not a.auto_size
    advisor_line = None
    if no_size or a.suggest_only:
        rec, advisor_line = size_tradeoff(src, a, brand, verbose=True)
        if a.suggest_only:
            if rec is None:
                print(f'SUGGEST=native {src.size[0]}x{src.size[1]}')
            else:
                g2 = _grid_for_long(src, rec)
                print(f'SUGGEST={g2[0]}x{g2[1]}')
            return
        if rec is None:
            a.grid = src.size               # native 1:1: every source pixel is one bead
        elif default_board:
            a.long_edge = DEFAULT_BOARD     # the default: fits a 60x60 board
            print(f'DEFAULT_BOARD {DEFAULT_BOARD}x{DEFAULT_BOARD} 豆板（长边 {DEFAULT_BOARD} 格）；'
                  f'评估器推荐 {rec} 格（可按需改用）')
        else:
            a.long_edge = rec
    gw, gh = compute_grid(a, src)
    sources, cells, mode_r, _ = sample_cells(src, gw, gh, a.resample, a.sharpen, a.strip)
    work = [enhance(c, a.contrast, a.saturation) if c else None for c in cells]
    finals, rescued, added = quantize_cells(work, sources, gw, gh, brand, a.colors, a.min_count, a.dither)

    edge_removed = 0
    if a.clean_edges:
        occ = [(i % gw, i // gw) for i, c in enumerate(finals) if c]
        kept, edge_removed = clean_edge_points(occ, gw, gh)
        finals = [c if (i % gw, i // gw) in kept else None for i, c in enumerate(finals)]

    bridges = articulation_points([(i % gw, i // gw) for i, c in enumerate(finals) if c], gw, gh)
    sim = similarity_report(finals, sources)
    fid = fidelity_report(finals, gw, gh, src)

    counts = Counter(c for c in finals if c)
    palette = sorted(counts, key=lambda c: (lum(c), c))
    codes = {p: SYMBOLS[i] for i, p in enumerate(palette)}
    pcodes, pnames = {}, {}
    if brand:
        for rgb, code, nm in brand:
            pcodes.setdefault(rgb, code)
            pnames.setdefault(rgb, nm)
    names = {rgb: f'{pcodes[rgb]} {pnames[rgb]}'.strip() for rgb in pcodes}
    sheet = render_sheet(a, finals, gw, gh, palette, counts, names)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(a.output, optimize=True)
    if a.preview:
        a.preview.parent.mkdir(parents=True, exist_ok=True)
        render_preview(finals, gw, gh, a.preview)
    total = sum(counts.values())
    if a.shopping_list:
        a.shopping_list.parent.mkdir(parents=True, exist_ok=True)
        render_shopping_list(a.shopping_list, palette, counts, codes, pcodes, pnames)
    if a.html:
        a.html.parent.mkdir(parents=True, exist_ok=True)
        render_html(a.html, finals, gw, gh, palette, counts, codes, pcodes, pnames, a, total)

    phys = f'{gw*a.bead_size/10:.1f}x{gh*a.bead_size/10:.1f}cm'
    print(f'GRID={gw}x{gh} RESAMPLE={mode_r} PALETTE={a.palette_name} '
          f'COLORS={len(palette)} BEADS={sum(counts.values())} BLANK={gw*gh-sum(counts.values())} PHYS={phys}')
    if advisor_line:
        print(f'{"SIZE_CHECK 评估器推荐" if default_board else "AUTO_SIZED"} {advisor_line}')
    if sim:
        print(f"QUANTIZE dE76 mean={sim['mean']:.1f} p95={sim['p95']:.1f} over15={sim['over15']:.1f}% (bead vs cell average; grid-size blind)")
    if fid:
        verdict = '优' if fid['mean'] <= 6 else ('良' if fid['mean'] <= 10 else '建议加格或加色')
        print(f"FIDELITY dE76 mean={fid['mean']:.1f} over15={fid['over15']:.1f}% ({verdict}) vs original at fixed size")
    if edge_removed:
        print(f'EDGE_REMOVED={edge_removed}')
    if rescued:
        print(f'DETAIL_RESCUE={rescued} cells re-mapped to true nearest brand colors (+{added} detail colors)')
    if bridges:
        ex = ' '.join(f'({x},{y})' for x, y in bridges[:8])
        print(f'WARN_BRIDGES={len(bridges)} fragile 1-cell-wide spot(s): {ex}')
    return {'gw': gw, 'gh': gh, 'finals': finals, 'palette': palette, 'counts': counts, 'mode': mode_r}

if __name__ == '__main__':
    main()
