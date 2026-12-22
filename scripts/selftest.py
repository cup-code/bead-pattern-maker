#!/usr/bin/env python3
"""Self-test for make_bead_pattern.py (stdlib + Pillow, no pytest).

    python3 scripts/selftest.py                       synthetic fixtures only, ~20 s
    python3 scripts/selftest.py --images DIR          also re-check real images listed in
                                                      DIR/expected.json (file, flags, suggest)
    python3 scripts/selftest.py --images DIR --update rewrite expected.json from current output

Run it after every change to the script. Checks listed in KNOWN_ISSUES are
expected to fail: they document a real defect. When one starts passing, the
defect is fixed - remove it from KNOWN_ISSUES."""
import argparse
import contextlib
import io
import json
import re
import sys
import tempfile
import traceback
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_bead_pattern as m                     # noqa: E402

SCRATCH = Path(tempfile.gettempdir()) / 'bead_selftest_output.png'   # never inside the image folder

WHITE = (255, 255, 255, 255)
BLUE = (137, 206, 240, 255)
RED = (224, 63, 64, 255)
MOUTH = (172, 40, 39, 255)
PEACH = (251, 199, 184, 255)
CREAM = (247, 237, 217, 255)          # 12 dE from white: a pompom the cutout must keep
BLACK = (0, 0, 0, 255)


def run(args):
    """main() in-process. Returns (state, printed output)."""
    buf = io.StringIO()
    sys.argv = ['make_bead_pattern.py'] + [str(a) for a in args]
    with contextlib.redirect_stdout(buf):
        state = m.main()
    return state, buf.getvalue()


def face(path, shadow=False):
    """Flat face on white: blue outline, white beard, two black eyes, red nose,
    dark-red mouth, and a cream pompom touching the background."""
    im = Image.new('RGBA', (420, 420), WHITE)
    d = ImageDraw.Draw(im)
    if shadow:                                   # soft pink shadow: a ramp, darkest in the middle
        for i in range(30, 0, -1):
            t = (30 - i) / 30
            d.ellipse((210 - i * 3, 380 - i, 210 + i * 3, 380 + i),
                      fill=tuple(round(255 - t * (255 - c)) for c in (240, 170, 180)) + (255,))
    d.ellipse((90, 130, 330, 370), fill=WHITE, outline=BLUE, width=12)
    d.rectangle((150, 60, 270, 160), fill=RED)
    d.ellipse((262, 95, 312, 145), fill=CREAM)
    d.ellipse((130, 190, 290, 280), fill=PEACH)
    d.ellipse((165, 215, 180, 230), fill=BLACK)
    d.ellipse((215, 215, 230, 230), fill=BLACK)
    d.ellipse((185, 240, 215, 268), fill=RED)
    d.arc((175, 250, 235, 300), 20, 160, fill=MOUTH, width=10)
    im.convert('RGB').save(path)
    return path


def sprite(path):
    """16x16 pixel art, three exact colors."""
    im = Image.new('RGB', (16, 16), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle((2, 2, 13, 13), fill=(30, 60, 200))
    d.rectangle((5, 5, 10, 10), fill=(250, 210, 40))
    im.save(path)
    return path


# ---------------- checks on the rules ----------------

def cutout_keeps_pompom(tmp):
    p = face(tmp / 'face.png')
    out, kept, restored = m.cutout_background(Image.open(p).convert('RGBA'))
    a = out.getchannel('A')
    assert a.getpixel((5, 5)) == 0, 'background not removed'
    assert restored > 100, f'pompom not restored ({restored} px)'
    inside = sum(1 for x in range(272, 303) for y in range(105, 136) if a.getpixel((x, y)) > 0)
    assert inside >= 0.9 * 31 * 31, f'pompom incomplete ({inside} px)'
    assert a.getpixel((210, 330)) == 255, 'white beard inside the outline was removed'


def cutout_leaves_soft_edges(tmp):
    p = face(tmp / 'shadow.png', shadow=True)
    out, kept, restored = m.cutout_background(Image.open(p).convert('RGBA'))
    a = out.getchannel('A')
    assert restored == 0, f'soft shadow edge restored ({restored} px)'
    assert a.getpixel((210, 378)) == 255, 'shadow core removed'
    assert a.getpixel((210, 400)) == 0 and a.getpixel((60, 380)) == 0, 'soft shadow edge kept'


def default_board(tmp):
    p = face(tmp / 'face.png')
    state, out = run([p, tmp / 'o.png'])
    assert max(state['gw'], state['gh']) == 60, f"long edge {max(state['gw'], state['gh'])}, expected 60"
    assert 'DEFAULT_BOARD' in out and 'SIZE_CHECK' in out, 'default-board report lines missing'
    assert 'SUGGEST=' not in out


def explicit_sizes(tmp):
    p = face(tmp / 'face.png')
    for flags, want in ((['--physical', '15x10'], (30, 20)),
                        (['--physical', '15x10', '--bead-size', '2.6'], (58, 38)),
                        (['--long-edge', '29'], (29, 29)),
                        (['--grid', '40x38'], (40, 38))):
        state, _ = run([p, tmp / 'o.png'] + flags)
        assert (state['gw'], state['gh']) == want, f"{' '.join(flags)}: {state['gw']}x{state['gh']}, expected {want}"


def auto_size_follows_evaluation(tmp):
    p = face(tmp / 'face.png')
    _, out = run([p, tmp / 'o.png', '--suggest-only'])
    want = next(l.split('=')[1] for l in out.splitlines() if l.startswith('SUGGEST='))
    state, out2 = run([p, tmp / 'o.png', '--auto-size'])
    got = f"{state['gw']}x{state['gh']}"
    assert got == want, f'--auto-size gave {got}, evaluation says {want}'


def pixel_art_is_native(tmp):
    p = sprite(tmp / 'sprite.png')
    state, out = run([p, tmp / 'o.png'])
    assert (state['gw'], state['gh']) == (16, 16), f"sprite scaled to {state['gw']}x{state['gh']}"
    assert state['mode'] == 'nearest', 'pixel art was area-averaged'
    rgb = Image.open(p).convert('RGB').getcolors(16)
    want = {c for _, c in rgb if c != (255, 255, 255)}
    assert set(state['palette']) == want, f'colors changed: {sorted(state["palette"])} vs {sorted(want)}'


def sheet_invariants(tmp):
    p = face(tmp / 'face.png')
    state, _ = run([p, tmp / 'o.png', '--long-edge', '60'])
    finals, counts, palette = state['finals'], state['counts'], state['palette']
    beads = sum(1 for c in finals if c)
    assert beads + finals.count(None) == state['gw'] * state['gh'], 'beads + blanks != grid'
    assert sum(counts.values()) == beads, 'legend counts do not sum to the bead total'
    assert set(counts) == set(palette) and len(palette) == len(set(palette)), 'legend colors inconsistent'
    assert all(f in set(palette) for f in finals if f), 'a cell has a color outside the legend'
    assert (tmp / 'o.png').is_file(), 'sheet not written'


def key_parts_survive(tmp):
    """On the default board the face still has both eyes, the mouth and the pompom."""
    p = face(tmp / 'face.png')
    state, _ = run([p, tmp / 'o.png'])
    def near(c, ref, lim):
        return m.dE(m.rgb_to_lab(c), m.rgb_to_lab(ref[:3])) <= lim
    palette = state['palette']
    assert any(near(c, BLACK, 25) for c in palette), f'no eye color in palette {palette}'
    assert any(near(c, CREAM, 8) for c in palette), f'no pompom color in palette {palette}'


def rescued_colors(out):
    """Number of detail colors the rescue pass added (small on purpose)."""
    hit = re.search(r'\+(\d+) detail colors', out)
    return int(hit.group(1)) if hit else 0


def brand_palette(tmp):
    p = face(tmp / 'face.png')
    state, out = run([p, tmp / 'o.png', '--long-edge', '60', '--palette', 'perler', '--colors', '12', '--min-count', '10'])
    pal, _ = m.load_palette('perler')
    allowed = {c for c, _, _ in pal}
    assert all(c in allowed for c in state['palette']), 'a color is not a Perler color'
    small = [c for c, n in state['counts'].items() if n < 10]
    assert len(small) <= rescued_colors(out), f'{len(small)} colors under --min-count 10, {rescued_colors(out)} of them rescued details'


def min_count(tmp):
    p = face(tmp / 'face.png')
    state, out = run([p, tmp / 'o.png', '--long-edge', '60', '--colors', '12', '--min-count', '60'])
    small = [c for c, n in state['counts'].items() if n < 60]
    assert len(small) <= rescued_colors(out), f'{len(small)} colors under --min-count 60, {rescued_colors(out)} of them rescued details'


def deterministic(tmp):
    p = face(tmp / 'face.png')
    a, _ = run([p, tmp / 'a.png', '--long-edge', '60'])
    b, _ = run([p, tmp / 'b.png', '--long-edge', '60'])
    assert a['finals'] == b['finals'], 'two runs differ'


def optional_outputs(tmp):
    p = face(tmp / 'face.png')
    run([p, tmp / 'o.png', '--long-edge', '40', '--preview', tmp / 'p.png',
         '--shopping-list', tmp / 'l.csv', '--html', tmp / 'v.html'])
    for f in ('p.png', 'l.csv', 'v.html'):
        assert (tmp / f).is_file() and (tmp / f).stat().st_size > 0, f'{f} not written'


def unreadable_input(tmp):
    try:
        run([tmp / 'missing.png', tmp / 'o.png'])
    except SystemExit as e:
        assert 'cannot read image' in str(e), f'unexpected message: {e}'
    else:
        raise AssertionError('missing input did not stop the script')


def cutout_off_keeps_frame(tmp):
    p = face(tmp / 'face.png')
    state, _ = run([p, tmp / 'o.png', '--long-edge', '60', '--cutout', 'off'])
    assert state['finals'].count(None) == 0, 'white background emptied although --cutout off was given'


def default_leaves_light_background_empty(tmp):
    p = face(tmp / 'face.png')
    state, _ = run([p, tmp / 'o.png', '--long-edge', '60'])
    finals, counts = state['finals'], state['counts']
    assert finals.count(None) > 0.4 * len(finals), 'white canvas around the motif was not left empty'
    white = [c for c, n in counts.items() if min(c) > 245]
    assert white and counts[white[0]] > 20, 'white beard inside the outline was not kept'


def blend_colors(state):
    """Small palette colors that exist only as a rim between two other palette
    colors: anti-aliasing turned into a bead color. It is not worth buying, and
    it tints small details (a dark-red mouth next to white comes out pink)."""
    finals, counts, gw = state['finals'], state['counts'], state['gw']
    pal = [c for c in state['palette'] if counts[c]]
    total = sum(counts.values())
    lab = {c: m.rgb_to_lab(c) for c in pal}
    found = []
    for x in pal:
        if counts[x] > 0.15 * total:
            continue
        cells = [i for i, f in enumerate(finals) if f == x]
        for ia, a in enumerate(pal):
            for b in pal[ia + 1:]:
                if x in (a, b):
                    continue
                ax, bx, ab = m.dE(lab[a], lab[x]), m.dE(lab[b], lab[x]), m.dE(lab[a], lab[b])
                if min(ax, bx) <= 5 or ax + bx >= 1.15 * ab:
                    continue                 # x is not a mix of a and b
                on_edge = 0
                for i in cells:              # a cell of x touching both a and b
                    side = {finals[j] for j in (i-1, i+1, i-gw, i+gw)
                            if 0 <= j < len(finals) and abs(j % gw - i % gw) <= 1}
                    if a in side and b in side:
                        on_edge += 1
                if on_edge >= 0.5 * len(cells):
                    found.append(f'#{x[0]:02X}{x[1]:02X}{x[2]:02X} ({counts[x]} beads, a rim between '
                                 f'#{a[0]:02X}{a[1]:02X}{a[2]:02X} and #{b[0]:02X}{b[1]:02X}{b[2]:02X})')
    return found


def no_blend_colors(state):
    found = blend_colors(state)
    assert not found, 'blend color became a bead color: ' + '; '.join(found)


def blend_color_on_synthetic_face(tmp):
    p = face(tmp / 'face.png')
    state, _ = run([p, tmp / 'o.png', '--long-edge', '104', '--colors', '8'])
    no_blend_colors(state)


CHECKS = [
    ('cutout keeps a near-background pompom', cutout_keeps_pompom, False),
    ('cutout removes soft edges, keeps the shadow core', cutout_leaves_soft_edges, False),
    ('default board is 60x60', default_board, False),
    ('explicit sizes', explicit_sizes, False),
    ('--auto-size follows the evaluation', auto_size_follows_evaluation, False),
    ('pixel art maps 1:1 with exact colors', pixel_art_is_native, False),
    ('sheet invariants (counts, legend, grid)', sheet_invariants, False),
    ('eyes and pompom survive on the default board', key_parts_survive, False),
    ('brand palette: only real colors, --min-count', brand_palette, False),
    ('--min-count', min_count, False),
    ('deterministic output', deterministic, False),
    ('optional outputs still work', optional_outputs, False),
    ('unreadable input: clean error', unreadable_input, False),
    ('--cutout off keeps the whole frame', cutout_off_keeps_frame, False),
    ('no flag: light canvas empty, white inside kept', default_leaves_light_background_empty, False),
    ('no edge blend becomes a bead color of its own', blend_color_on_synthetic_face, False),
]

# checks that can run on any generated pattern (also on real images, see expected.json)
STATE_CHECKS = {'no_blend_colors': no_blend_colors}


def real_images(folder, update):
    """Each expected.json entry is either a size expectation (suggest) or a
    pattern check (check, optionally known: true while the defect is open)."""
    exp = folder / 'expected.json'
    cases = json.loads(exp.read_text(encoding='utf-8')) if exp.exists() else []
    if not cases:
        print(f'no expected.json in {folder}')
        return 0
    changed = 0
    results = []
    for case in cases:
        label = f'{case["file"]:16s} [{case["flags"]}]'
        if 'check' in case:
            state, _ = run([folder / case['file'], SCRATCH] + case['flags'].split())
            try:
                STATE_CHECKS[case['check']](state)
            except AssertionError as e:
                if case.get('known'):
                    print(f'XFAIL  {label}  {case["check"]}  -  {e}')
                else:
                    changed += 1
                    print(f'FAIL   {label}  {case["check"]}  -  {e}')
            else:
                if case.get('known'):
                    changed += 1
                    print(f'XPASS  {label}  {case["check"]}  -  known issue fixed: set known to false')
                else:
                    print(f'ok     {label}  {case["check"]}')
            continue
        _, out = run([folder / case['file'], SCRATCH, '--suggest-only'] + case['flags'].split())
        got = next((l.split('=')[1] for l in out.splitlines() if l.startswith('SUGGEST=')), None)
        expect = case['suggest']
        results.append(dict(case, suggest=got))
        if not update and got != expect:
            changed += 1
            print(f'CHANGED {label}  {got}  (expected {expect})')
        else:
            print(f'ok      {label}  {got}')
    if update:
        exp.write_text(json.dumps(results + [c for c in cases if 'check' in c], ensure_ascii=False, indent=1),
                       encoding='utf-8')
        print(f'wrote {exp}')
    return changed


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--images', type=Path, help='folder of real images with expected.json')
    ap.add_argument('--update', action='store_true', help='rewrite expected.json from current output')
    a = ap.parse_args()
    bad = 0
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        for name, fn, known in CHECKS:
            try:
                fn(tmp)
            except AssertionError as e:
                bad += 0 if known else 1
                print(('XFAIL  ' if known else 'FAIL   ') + name + f'  -  {e}')
            except Exception:
                bad += 1
                print('ERROR  ' + name)
                traceback.print_exc()
            else:
                if known:
                    bad += 1
                    print('XPASS  ' + name + '  -  known issue fixed: remove it from the known list')
                else:
                    print('ok     ' + name)
    if a.images:
        bad += real_images(a.images, a.update)
    print('FAILED' if bad else 'ALL PASSED')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
