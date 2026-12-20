"""Paper Collage (Style 05): the speaker as a cut-out sticker on cardboard, with a torn-paper collage
above them that acts out what they are saying, handwritten captions, taped notes and paper sounds.

Used by camera mode ("Speaking To Your Audience") when the agent picks PAPER COLLAGE. The cut is made
first, exactly as before; this module then rebuilds the picture around the speaker:

  palette    every paper tone, worked out from two colours the agent chooses (or a named preset)
  placement  where the speaker's head is, so the sticker lands in the same spot on every video
  schedule   turns the planner's word numbers into timed sheets, notes and captions
  layers     draws the paper in a headless browser: one layer behind the speaker, one in front
  compose    cuts the speaker out frame by frame (MODNet), gives them a sticker outline and a
             shadow, and stacks cardboard / collage / speaker / pocket and captions, with paper grain
  sounds     one paper sound per sheet plus a few accents, laid under the untouched voice

Like the Graphics Box this is optional equipment: available() says when a piece is missing, and a
video with no clear face raises ValueError so the engine can hand back the clean cut instead.
"""
import colorsys, json, os, re, subprocess, shutil, wave

HERE = os.path.dirname(os.path.abspath(__file__))
PAPER = os.path.join(HERE, 'paper')
FPS = 30
W, H = 1080, 1920
MAX_SECONDS = 150                 # every frame is cut out by hand, so to speak: long talks get the clean cut
REG_Y0, REG_Y1 = 880, 1500        # the band of the frame the sticker lives in
FACE_H = 350                      # how tall the face is drawn, so every speaker ends up the same size
FACE_TOP = 1015                   # where the forehead sits
POCKET_Y = 1440
MODEL_URL = 'https://huggingface.co/Xenova/modnet/resolve/main/onnx/model.onnx'

# name -> (cardboard, accent). Everything else is derived, so a custom pair works the same way.
PALETTES = {
    'kraft':     ('#C7A277', '#006900'),
    'midnight':  ('#1E2A44', '#F2B705'),
    'blush':     ('#E7C3BC', '#A61E4D'),
    'ocean':     ('#8FB8CC', '#E4572E'),
    'newsprint': ('#D8D4C6', '#151515'),
    'sunset':    ('#F2B880', '#6B2D8F'),
    'forest':    ('#AEBF9A', '#0E3B17'),
    'royal':     ('#0443AB', '#FBC716'),
}


# ---------------------------------------------------------------- colour
def _rgb(hexs):
    h = hexs.lstrip('#')
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _hex(rgb):
    return '#%02X%02X%02X' % tuple(int(round(max(0.0, min(1.0, c)) * 255)) for c in rgb)


def _mix(a, b, t):
    A, B = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * t for x, y in zip(A, B)))


def _shade(hexs, light=1.0, sat=1.0):
    h, l, s = colorsys.rgb_to_hls(*_rgb(hexs))
    return _hex(colorsys.hls_to_rgb(h, max(0.0, min(1.0, l * light)), max(0.0, min(1.0, s * sat))))


def _lum(hexs):
    r, g, b = _rgb(hexs)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def palette(spec):
    """'kraft', or 'paper:#RRGGBB,#RRGGBB' style specs -> every colour the page and the sticker need.
    Anything unreadable falls back to kraft, so a bad value can never break a video."""
    s = str(spec or '').strip().lower()
    s = s[6:] if s.startswith('paper:') else s
    base, accent = PALETTES['kraft']
    if s in PALETTES:
        base, accent = PALETTES[s]
    else:
        m = re.fullmatch(r'(#[0-9a-f]{6}),(#[0-9a-f]{6})', s)
        if m:
            base, accent = m.group(1).upper(), m.group(2).upper()
    dark = _lum(base) < 0.22
    sheet = _mix('#F3ECD9', base, 0.10 if not dark else 0.04)
    return {
        'base': base, 'accent': accent,
        'base-d': _shade(base, 0.76, 1.05) if not dark else _shade(base, 1.45, 0.9),
        'base-l': _mix(base, '#FFFFFF', 0.28),
        'sheet': sheet, 'sheet2': _mix(accent, sheet, 0.66),
        'accent-d': _shade(accent, 0.55),
        # a pale accent (gold, pink) cannot be read as writing on cream paper: its ink is a deeper shade of itself
        'accent-ink': accent if _lum(accent) < 0.42 else _shade(accent, 0.60, 1.1),
        'ink': '#2A2C29', 'scrap': '#F6F2E8', 'core': '#FBF8F0', 'neg': '#CF2E26',
        'on-accent': '#FFFFFF' if _lum(accent) < 0.50 else '#2A2C29',
        'bottom': _mix('#27333A', _shade(accent, 0.45), 0.22) if not dark else _shade(base, 0.55),
        'bottom2': '#2A2C29' if not dark else _shade(base, 0.38),
    }


def available():
    """(ok, why). The browser, the cut-out model and its runtime are installed separately."""
    try:
        import playwright.sync_api  # noqa: F401
        import cv2  # noqa: F401
        import onnxruntime  # noqa: F401
    except Exception as ex:
        return False, 'not installed: %s' % ex
    if not os.path.isfile(os.path.join(PAPER, 'paper.html')):
        return False, 'paper/paper.html is missing'
    return True, ''


def model_path(cache_dir):
    """The cut-out model ships beside this file; if it was left out of a deploy it is fetched once."""
    p = os.path.join(PAPER, 'modnet.onnx')
    if os.path.isfile(p) and os.path.getsize(p) > 20e6:
        return p
    p = os.path.join(cache_dir, 'modnet.onnx')
    if not (os.path.isfile(p) and os.path.getsize(p) > 20e6):
        import requests
        r = requests.get(MODEL_URL, timeout=300)
        r.raise_for_status()
        open(p + '.part', 'wb').write(r.content)
        os.replace(p + '.part', p)
    return p


# ---------------------------------------------------------------- where the speaker is
def placement(video, tmp):
    """How to scale and move the speaker so their face lands in the sticker spot, from the face found
    on a dozen stills. Returns {'s','tx','ty'} (canvas = s * source + t) or None when no face is clear."""
    import cv2
    import numpy as np
    import gfx
    det = cv2.FaceDetectorYN.create(os.path.join(gfx.GFX, 'face_yunet.onnx'), '', (540, 960), 0.75, 0.3, 20)
    boxes = []
    for f in gfx._stills(video, tmp, 12, 540, 960):
        _, faces = det.detect(cv2.imread(f))
        if faces is not None and len(faces):
            x, y, w, h = max(faces, key=lambda r: r[2] * r[3])[:4]
            if w >= 70:
                boxes.append((x * 2 + w, y * 2, h * 2))       # centre x, top, height - in full-frame pixels
    if len(boxes) < 4:
        return None
    cx, top, fh = (float(np.median([b[k] for b in boxes])) for k in range(3))
    s = max(0.5, min(1.2, FACE_H / fh))
    return {'s': s, 'tx': W / 2 - s * cx, 'ty': FACE_TOP - s * top, 'face_h': fh}


# ---------------------------------------------------------------- the planner's answer -> a timed plan
def _txt(v, limit):
    s = re.sub(r'\s+', ' ', str(v if v is not None else '')).strip()
    return re.sub(r'[<>{}\\]', '', s)[:limit].strip()


def _norm(w):
    return re.sub(r'[^a-z0-9]', '', str(w).lower())


def _clean_word(w):
    return re.sub(r'[,.;:"]+$', '', str(w).strip())


def captions(words, keys, total):
    """One or two words at a time, on the word. A caption scrap leaves during a real pause."""
    caps, i, n = [], 0, len(words)
    while i < n:
        a = words[i]
        text, last, j = _clean_word(a['w']), a, i + 1
        ends = re.search(r'[,.;:?!]$', str(a['w']).strip())
        if j < n and not ends:
            b = words[j]
            joined = text + ' ' + _clean_word(b['w'])
            if len(joined) <= 13 and b['s'] - a['e'] < 0.25:
                text, last, j = joined, b, j + 1
        key = any(k in keys for k in range(i, j))
        nxt = words[j]['s'] if j < n else total
        out = nxt if nxt - last['e'] < 0.9 else last['e'] + 0.45
        if text:
            caps.append({'in': round(float(a['s']), 3), 'out': round(float(min(out, total)), 3), 'text': text, 'key': key})
        i = j
    return caps


def schedule(raw, words, total):
    """Validate the planner's sheets, notes and key words and put them on the clock. Returns the plan
    paper.html builds from (without the palette). Anything malformed, off-limits or too crowded is
    dropped: a missing sheet shows cardboard for a beat, a wrong one would be worse."""
    import gfx
    n = len(words)

    def idx(i):
        try:
            i = int(i)
        except (TypeError, ValueError):
            return None
        return i if 0 <= i < n else None

    def at(i):
        i = idx(i)
        return None if i is None else float(words[i]['s'])

    def clean(*texts):
        t = ' | '.join(x for x in texts if x)
        return not (gfx.CARRIERS.search(t) or gfx.MONEY_CLAIM.search(t))

    raw = raw if isinstance(raw, dict) else {}
    sheets = []
    for sc in raw.get('sheets') if isinstance(raw.get('sheets'), list) else []:
        if not isinstance(sc, dict) or idx(sc.get('start')) is None:
            continue
        start = idx(sc.get('start'))
        typ = str(sc.get('type', ''))
        o = {'type': typ, 'title': _txt(sc.get('title'), 26).upper(), '_start': float(words[start]['s'])}
        marks, said = [], [o['title']]

        def land(i):
            t = at(i)
            if t is not None and idx(i) >= start:
                marks.append(t)
                return t
            return None
        ok = False
        if typ == 'letters':
            word = re.sub(r'[^A-Za-z0-9!? ]', '', _txt(sc.get('word'), 12)).upper()
            t = land(sc.get('on'))
            if word and t is not None:
                o.update({'word': word, 'at': t})
                said.append(word)
                sb = sc.get('sub') if isinstance(sc.get('sub'), dict) else None
                if sb and _txt(sb.get('text'), 30):
                    ts = land(sb.get('on'))
                    if ts is not None:
                        o['sub'] = {'text': _txt(sb.get('text'), 30), 'at': ts}
                        said.append(o['sub']['text'])
                o.pop('title')
                ok = True
        elif typ == 'list':
            items = []
            for it in (sc.get('items') or [])[:4]:
                if isinstance(it, dict) and _txt(it.get('text'), 24):
                    t = land(it.get('on'))
                    if t is not None:
                        items.append({'text': _txt(it.get('text'), 24), 'at': t, 'mark': 'cross' if it.get('mark') == 'cross' else 'tick'})
                        said.append(items[-1]['text'])
            if len(items) >= 2:
                o['items'] = items
                ok = True
        elif typ == 'stickers':
            items = []
            for it in (sc.get('items') or [])[:3]:
                if isinstance(it, dict) and _txt(it.get('caption'), 14) and gfx._emo(it.get('emoji')):
                    t = land(it.get('on'))
                    if t is not None:
                        items.append({'emoji': gfx._emo(it.get('emoji')), 'caption': _txt(it.get('caption'), 14).upper(), 'at': t})
                        said.append(items[-1]['caption'])
            if len(items) >= 2:
                o['items'] = items
                ok = True
        elif typ == 'calendar':
            t = land(sc.get('on'))
            try:
                days, crossed = int(sc.get('days', 28)), int(sc.get('crossed', 0))
            except (TypeError, ValueError):
                days = crossed = 0
            if t is not None and 7 <= days <= 35 and 1 <= crossed <= days:
                u = at(sc.get('until'))
                o.update({'days': days, 'crossed': crossed, 'at': t, 'circle': bool(sc.get('circle')),
                          'until': min(max(t + 0.5, u if u and u > t else t + 1.4), t + 4.0)})
                marks.append(o['until'])
                ok = True
        elif typ == 'versus':
            a, b = sc.get('left'), sc.get('right')
            if isinstance(a, dict) and isinstance(b, dict) and _txt(a.get('text'), 22) and _txt(b.get('text'), 22):
                ta, tb = land(a.get('on')), land(b.get('on'))
                if ta is not None and tb is not None and tb > ta:
                    o['left'] = {'text': _txt(a.get('text'), 22), 'at': ta}
                    o['right'] = {'text': _txt(b.get('text'), 22), 'at': tb}
                    said += [o['left']['text'], o['right']['text']]
                    marks.append(tb + 0.7)
                    o.pop('title')
                    ok = True
        elif typ == 'number':
            t = land(sc.get('on'))
            m = re.fullmatch(r'\d{1,5}', str(sc.get('value', '')).replace(',', '').strip())
            if t is not None and m:
                o.update({'value': m.group(0), 'suffix': re.sub(r'[^%+xX]', '', _txt(sc.get('suffix'), 2)),
                          'caption': _txt(sc.get('caption'), 28), 'at': t})
                said.append(o['value'] + ' ' + o['caption'])
                o.pop('title')
                ok = not gfx.RATE.search(o['caption'])
        elif typ == 'comment':
            kw = re.sub(r'[^A-Za-z0-9]', '', _txt(sc.get('keyword'), 10)).upper()
            t = land(sc.get('on'))
            if kw and t is not None:
                o.update({'keyword': kw, 'at': t})
                o.pop('title')
                ok = True
        elif typ == 'quote':
            i0 = idx(sc.get('on'))
            try:
                cnt = int(sc.get('count', 0))
            except (TypeError, ValueError):
                cnt = 0
            if i0 is not None and i0 >= start and 2 <= cnt <= 9 and i0 + cnt <= n:
                ks = set(k for k in (idx(x) for x in (sc.get('key') or [])) if k is not None) \
                    if isinstance(sc.get('key'), list) else set()
                o['words'] = [{'text': _clean_word(words[k]['w']), 'at': float(words[k]['s']), 'key': k in ks}
                              for k in range(i0, i0 + cnt)]                   # the speaker's own words, word for word
                marks += [o['words'][0]['at'], o['words'][-1]['at'] + 0.4]
                o.pop('title')
                ok = True                                                    # spoken words are captions too: no money rule here
        if not ok or not marks or (typ != 'quote' and not clean(*said)):
            continue
        if 'title' in o and not o['title']:
            o.pop('title')
        o['_first'], o['_last'] = min(marks), max(marks)
        sheets.append(o)
    sheets.sort(key=lambda s: s['_start'])
    out = []
    for k, o in enumerate(sheets):
        # a sheet goes up as its beat begins - but never sits empty: a titled sheet may wait a moment
        # for its first piece, a bare one arrives just ahead of it
        t_in = max(0.0, o['_start'] - 0.15, o['_first'] - (1.6 if o.get('title') else 0.5))
        if not out:
            t_in = 0.0                                    # the first sheet is up on frame one...
            if o['type'] == 'letters' and o['at'] < 1.5:
                o['at'] = -1.0                            # ...with the hook word already on it
        if out and t_in < out[-1]['in'] + 2.2:
            continue                                      # a sheet needs a couple of seconds to be read
        t_in = round(t_in * FPS / 2) * 2 / FPS            # on the stop-motion grid
        o = {key: v for key, v in o.items() if not key.startswith('_')}
        o.update({'id': 'sh%d' % (len(out) + 1), 'in': t_in, 'out': total + 5.0})
        if out:
            out[-1]['out'] = t_in
        out.append(o)

    if not out:
        # The planner gave nothing usable. The top of the frame must not sit empty for a whole video, so
        # the speaker's own opening words of each sentence go up as handwritten quote sheets instead.
        k = 0
        while k < n:
            j = k
            while j < n - 1 and j - k < 6 and not re.search(r'[.?!]$', str(words[j]['w']).strip()):
                j += 1
            t0 = float(words[k]['s'])
            if j - k >= 1 and (not out or t0 >= out[-1]['in'] + 5.0):
                t_in = 0.0 if not out else round(max(0.0, t0 - 0.4) * FPS / 2) * 2 / FPS
                if out:
                    out[-1]['out'] = t_in
                out.append({'id': 'sh%d' % (len(out) + 1), 'type': 'quote', 'in': t_in, 'out': total + 5.0,
                            'words': [{'text': _clean_word(words[i]['w']), 'at': float(words[i]['s']), 'key': False}
                                      for i in range(k, j + 1)]})
            while j < n and not re.search(r'[.?!]$', str(words[j]['w']).strip()):
                j += 1                                    # on to the start of the next sentence
            k = j + 1

    notes, side = [], 0
    for nt in raw.get('notes') if isinstance(raw.get('notes'), list) else []:
        if not isinstance(nt, dict):
            continue
        i, text = idx(nt.get('on')), _txt(nt.get('text'), 34)
        if i is None or not text or not clean(text):
            continue
        tw = [_norm(x) for x in text.split() if _norm(x)]
        near = [_norm(w['w']) for w in words[max(0, i - 8):i + 9]]
        if not tw or len(tw) > 6 or not all(x in near for x in tw):
            continue                                      # a note is the speaker's exact words, or it is not a note
        t = float(words[i]['s'])
        if notes and t < notes[-1]['in'] + 2.6:
            continue
        lines, cur = [], ''
        for wd in text.split():
            if cur and len(cur) + 1 + len(wd) > 9:
                lines.append(cur)
                cur = wd
            else:
                cur = (cur + ' ' + wd).strip()
        lines.append(cur)
        if len(lines) > 3:
            continue
        t_in = round(t * FPS / 2) * 2 / FPS
        if notes:
            notes[-1]['out'] = min(notes[-1]['out'], t_in - 0.2)
        notes.append({'id': 'nt%d' % (len(notes) + 1), 'in': t_in, 'out': min(t_in + 3.4, total), 'lines': lines,
                      'side': 'left' if side % 2 == 0 else 'right'})
        side += 1
    notes = notes[:max(1, int(total / 6))]

    keys = set(k for k in (idx(x) for x in (raw.get('key') or [])) if k is not None) if isinstance(raw.get('key'), list) else set()
    keys = set(sorted(keys)[:max(2, int(total / 5))])
    return {'total': total, 'pocket': POCKET_Y, 'sheets': out, 'notes': notes, 'captions': captions(words, keys, total)}


# ---------------------------------------------------------------- paper layers (headless browser)
def layers(plan, tmp):
    """Draw the two paper layers for every frame. Frames where nothing moved share a picture, so the
    result is an index: (back picture, front picture) per frame. Returns (index, back files, front files)."""
    from playwright.sync_api import sync_playwright
    out = os.path.join(tmp, 'paper_layers')
    os.makedirs(out, exist_ok=True)
    n = int(round(plan['total'] * FPS))
    index, backs, fronts, seen_b, seen_f = [], [], [], {}, {}
    clip_f = {'x': 0, 'y': 1300, 'width': W, 'height': H - 1300}
    with sync_playwright() as pw:
        b = pw.chromium.launch(args=['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'])
        try:
            page = b.new_page(viewport={'width': W, 'height': H}, device_scale_factor=1)
            page.goto('file://' + os.path.join(PAPER, 'paper.html'))
            page.evaluate("""() => Promise.all([['700 40px Hand'],['400 40px Hand'],['400 40px Marker'],['400 40px Brush'],
                                                ['400 40px Tall'],['900 40px Fat']].map(f => document.fonts.load(f[0])))""")
            report = page.evaluate('p => window.build(p)', plan)
            page.evaluate('() => Promise.all([...document.images].map(i => i.decode().catch(() => 0)))')
            for f in range(n):
                sb, sf = page.evaluate('t => window.render(t)', f / FPS)
                if sb not in seen_b:
                    p = os.path.join(out, 'b%05d.jpg' % len(backs))        # opaque, so a JPEG: quick to write and to read back
                    page.evaluate("() => { document.body.className = 'only-back'; }")
                    page.screenshot(path=p, type='jpeg', quality=93)
                    seen_b[sb] = len(backs)
                    backs.append(p)
                if sf not in seen_f:
                    p = os.path.join(out, 'f%05d.png' % len(fronts))
                    page.evaluate("() => { document.body.className = 'only-front'; }")
                    page.screenshot(path=p, clip=clip_f, omit_background=True)
                    seen_f[sf] = len(fronts)
                    fronts.append(p)
                index.append((seen_b[sb], seen_f[sf]))
        finally:
            b.close()
    return index, backs, fronts, [r['id'] for r in report if not r['ok']]


# ---------------------------------------------------------------- grain, sticker, compositing
def grain(seed=7):
    """Paper tooth, as a multiply map (uint8, about 190-255): fine fibre noise over soft mottling."""
    import cv2
    import numpy as np
    r = np.random.default_rng(seed)
    fine = r.normal(0, 1, (H, W)).astype(np.float32)
    fine = cv2.GaussianBlur(fine, (0, 0), 0.8)
    mott = cv2.resize(r.normal(0, 1, (H // 24, W // 24)).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
    fib = np.zeros((H, W), np.float32)
    for _ in range(2600):                                 # short pale and dark fibres, like recycled board
        x, y, a, ln = r.integers(0, W), r.integers(0, H), r.uniform(0, np.pi), r.integers(6, 26)
        cv2.line(fib, (int(x), int(y)), (int(x + np.cos(a) * ln), int(y + np.sin(a) * ln)), float(r.choice([-1.0, 1.0])), 1, cv2.LINE_AA)
    g = 238 + 9.0 * fine / fine.std() + 7.0 * mott / mott.std() + 16.0 * cv2.GaussianBlur(fib, (0, 0), 0.6)
    return np.clip(g, 170, 255).astype(np.uint8)


def compose(cut, plan, pal, place, index, backs, fronts, audio_wav, out_path, tmp):
    """Read the cut frame by frame, cut the speaker out, and stack the layers. One pass, streamed:
    cardboard and collage (cached per picture), sticker shadow + outline + speaker, pocket and captions."""
    import cv2
    import numpy as np
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = max(1, min(4, os.cpu_count() or 2))
    sess = ort.InferenceSession(model_path(tmp), so, providers=['CPUExecutionProvider'])
    in_name = sess.get_inputs()[0].name
    s, tx, ty = place['s'], place['tx'], place['ty']
    RH = REG_Y1 - REG_Y0
    # the part of the source frame that can show inside the sticker band
    sx0, sx1 = max(0, int((0 - tx) / s)), min(W, int(np.ceil((W - tx) / s)))
    sy0, sy1 = max(0, int((REG_Y0 - ty) / s)), min(H, int(np.ceil((REG_Y1 - ty) / s)))
    if sx1 - sx0 < 200 or sy1 - sy0 < 200:
        raise ValueError('the speaker is too close to the edge of the frame to cut out')
    mw = 384
    mh = max(160, int(round(mw * (sy1 - sy0) / (sx1 - sx0) / 32)) * 32)
    # source crop -> band:  x_band = s * x_src + tx ;  y_band = s * y_src + ty - REG_Y0
    M_img = np.float32([[s, 0, tx + s * sx0], [0, s, ty - REG_Y0 + s * sy0]])
    M_mask = np.float32([[s * (sx1 - sx0) / mw, 0, tx + s * sx0], [0, s * (sy1 - sy0) / mh, ty - REG_Y0 + s * sy0]])
    G = grain()
    G3 = cv2.merge([G, G, G])
    ar, ag, ab = (int(pal['accent'][i:i + 2], 16) for i in (1, 3, 5))
    accent = np.array([ab, ag, ar], np.float32)
    ring_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (29, 29))
    cache = {'b': (-1, None), 'f': (-1, None, None)}

    def back(i):
        if cache['b'][0] != i:
            im = cv2.imread(backs[i], cv2.IMREAD_COLOR)
            cache['b'] = (i, cv2.multiply(im, G3, scale=1 / 255.0))
        return cache['b'][1]

    def front(i):
        if cache['f'][0] != i:
            im = cv2.imread(fronts[i], cv2.IMREAD_UNCHANGED)
            a = im[:, :, 3:4].astype(np.float32) / 255.0
            rgb = cv2.multiply(im[:, :, :3], G3[1300:], scale=1 / 255.0).astype(np.float32) * a
            cache['f'] = (i, rgb, 1.0 - a)
        return cache['f'][1], cache['f'][2]

    n = len(index)
    dec = subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-i', cut, '-vf', 'fps=%d,scale=%d:%d' % (FPS, W, H),
                            '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'], stdout=subprocess.PIPE)
    enc = subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', '%dx%d' % (W, H),
                            '-r', str(FPS), '-i', '-', '-i', audio_wav, '-map', '0:v', '-map', '1:a',
                            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '19', '-pix_fmt', 'yuv420p',
                            '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709',
                            '-c:a', 'aac', '-b:a', '192k', '-shortest', '-movflags', '+faststart', out_path],
                           stdin=subprocess.PIPE)
    state = {'prev': None, 'done': 0}
    fsz = W * H * 3

    def matte(src):
        crop = src[sy0:sy1, sx0:sx1]
        x = cv2.resize(crop, (mw, mh), interpolation=cv2.INTER_AREA)[:, :, ::-1].astype(np.float32) / 127.5 - 1.0
        return sess.run(None, {in_name: np.ascontiguousarray(x.transpose(2, 0, 1)[None])})[0][0, 0]

    def emit(f, src, m):
        crop = src[sy0:sy1, sx0:sx1]
        a = cv2.warpAffine(m, M_mask, (W, RH), flags=cv2.INTER_LINEAR, borderValue=0)
        a = a if state['prev'] is None else 0.65 * a + 0.35 * state['prev']   # steady the edge from frame to frame
        state['prev'] = a
        cutm = (cv2.GaussianBlur(a, (0, 0), 4.0) > 0.5).astype(np.uint8)     # a scissor cut, not a feathered matte
        nlab, lab, stats, _ = cv2.connectedComponentsWithStats(cutm, connectivity=8)
        if nlab > 2:                                                # keep the speaker, drop stray scraps of furniture
            keep = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
            cutm = (lab == keep).astype(np.uint8)
        hard = cv2.GaussianBlur(cutm.astype(np.float32), (0, 0), 1.1)
        ring = cv2.GaussianBlur(cv2.dilate(cutm, ring_k).astype(np.float32), (0, 0), 1.1)
        shadow = cv2.warpAffine(cv2.GaussianBlur(ring, (0, 0), 7.0), np.float32([[1, 0, 6], [0, 1, 10]]), (W, RH)) * 0.36
        person = cv2.warpAffine(crop, M_img, (W, RH), flags=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        bi, fi = index[f]
        canvas = back(bi).copy()
        reg = canvas[REG_Y0:REG_Y1].astype(np.float32)
        reg *= (1.0 - shadow)[:, :, None]
        reg += (accent - reg) * ring[:, :, None]
        reg += (person.astype(np.float32) - reg) * hard[:, :, None]
        canvas[REG_Y0:REG_Y1] = reg
        frgb, finv = front(fi)
        low = canvas[1300:].astype(np.float32)
        canvas[1300:] = low * finv + frgb
        enc.stdin.write(canvas.tobytes())
        state['done'] += 1

    # The cut-out model is the slow part, so it runs on every other frame; the frame in between gets
    # the average of its neighbours' mattes. The thick outline hides what little that costs.
    try:
        held, m_last = None, None
        for f in range(n):
            buf = dec.stdout.read(fsz)
            if len(buf) < fsz:
                break
            src = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            if f % 2 == 0:
                m = matte(src)
                if held is not None:
                    emit(held[0], held[1], 0.5 * (m_last + m))
                    held = None
                emit(f, src, m)
                m_last = m
            else:
                held = (f, src.copy())
        if held is not None:
            emit(held[0], held[1], m_last)
    finally:
        dec.stdout.close()
        dec.wait()
        enc.stdin.close()
        enc.wait()
    done = state['done']
    if enc.returncode != 0 or done == 0:
        raise RuntimeError('paper compose failed (encoder exit %s after %d frames)' % (enc.returncode, done))
    return done


# ---------------------------------------------------------------- paper sounds
SFX_PEAK = {'paper-flip': 0.04, 'impact': 0.06, 'whoosh-fast': 0.10, 'swish': 0.10, 'whoosh-soft': 0.16}


def sounds(cut, plan, out_wav):
    """The cut's own sound with paper sounds added on top. The voice is summed in untouched; each
    effect sits 8 dB under it and has its loudest point on its moment. Returns how many were laid."""
    import numpy as np
    SR = 48000
    raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', cut, '-vn', '-ac', '2', '-ar', str(SR), '-f', 'f32le', '-'],
                         capture_output=True, check=True).stdout
    voice = np.frombuffer(raw, np.float32).reshape(-1, 2).astype(np.float64)
    mono = voice.mean(axis=1)
    act = mono[np.abs(mono) > 0.01]
    v_rms = float(np.sqrt(np.mean(act ** 2))) if len(act) else 0.05
    lib = {}

    def load(name):
        if name not in lib:
            w = wave.open(os.path.join(PAPER, 'sfx', name + '.wav'), 'rb')
            x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float64) / 32768.0
            w.close()
            a = x[np.abs(x) > 0.02]
            lib[name] = x * ((v_rms * 10 ** (-8 / 20.0)) / (float(np.sqrt(np.mean(a ** 2))) if len(a) else 0.1))
        return lib[name]
    cues = []
    for k, sh in enumerate(plan['sheets']):
        cues.append((sh['in'] + 0.17, 'paper-flip' if k % 3 != 2 else 'whoosh-soft', 1.0))
        if sh['type'] in ('letters', 'comment'):
            cues.append((sh['at'] + 0.12, 'impact', 0.7))
    for k, nt in enumerate(plan['notes']):
        cues.append((nt['in'] + 0.1, 'swish', 0.6))
    cues.sort()
    kept, last, impacts = [], -9.0, 0
    for t, name, vol in cues:                             # sparse: never two on top of each other, two impacts at most
        if t - last < 0.8:
            continue
        if name == 'impact':
            if impacts >= 2:
                continue
            impacts += 1
        kept.append((t, name, vol))
        last = t
    fx = np.zeros(len(mono))
    for t, name, vol in kept:
        x = load(name) * vol
        i0 = int((t - SFX_PEAK[name]) * SR)
        if i0 < 0 or i0 >= len(fx):
            continue
        j = min(len(fx), i0 + len(x))
        fx[i0:j] += x[:j - i0]
    mix = voice + fx[:, None]
    pk = float(np.max(np.abs(mix))) if len(mix) else 0.0
    if pk > 0.98:                                         # never the voice: only the effects give way
        over = np.max(np.abs(voice)) if len(voice) else 0.0
        fx *= max(0.0, (0.98 - over)) / max(1e-6, float(np.max(np.abs(fx))))
        mix = voice + fx[:, None]
    w = wave.open(out_wav, 'wb')
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes((np.clip(mix, -1, 1) * 32767.0).astype(np.int16).tobytes())
    w.close()
    return len(kept)


def lay_on(cut, raw_plan, words, total, out_path, tmp, colours='kraft'):
    """The whole Paper Collage pass. Raises ValueError when there is nothing safe to build."""
    place = placement(cut, tmp)
    if place is None:
        raise ValueError('no clear face to cut out')
    pal = palette(colours)
    plan = schedule(raw_plan, words, total)
    plan['palette'] = pal
    index, backs, fronts, bad = layers(plan, tmp)
    wav = os.path.join(tmp, 'paper_mix.wav')
    nfx = sounds(cut, plan, wav)
    frames = compose(cut, plan, pal, place, index, backs, fronts, wav, out_path, tmp)
    shutil.rmtree(os.path.join(tmp, 'paper_layers'), ignore_errors=True)
    return {'out': out_path, 'frames': frames, 'sheets': len(plan['sheets']) - len(bad), 'notes': len(plan['notes']),
            'captions': len(plan['captions']), 'sounds': nfx, 'pictures': (len(backs), len(fronts)),
            'scale': round(place['s'], 3), 'colours': (pal['base'], pal['accent']),
            'types': [s['type'] for s in plan['sheets']]}
