"""Epic: the talking-to-camera take as an editorial piece.

The speaker sits in a rounded square on black, graded soft and warm with a little grain. Their own words
are the titles: set line by line in three voices (tall condensed serif capitals, small bold sans capitals,
a lower-case script), white with one accent colour, stacking up and then clearing. Every few seconds the
picture cuts away to B-roll that shows what is being said, and the video closes on an end card.

The planner (Claude) says how the words break into lines and where the cutaways go; schedule() checks all
of it and turns word numbers into times; broll.py finds the footage; the picture is one ffmpeg pass.
No music is added: this style is finished with a track in Instagram."""
import logging
import os
import re
import subprocess

import broll
from gfx import CARRIERS, MONEY_CLAIM, RATE

log = logging.getLogger('mda.epic')
HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(HERE, 'epic', 'fonts')
FPS = 30
MAX_SECONDS = 150                 # longer talks get the clean cut only
SQ_X, SQ_Y, SQ = 8, 428, 1064     # the rounded square on the 1080x1920 black canvas
RADIUS = 60
TOP_Y, BOT_Y, MID_Y = 345, 1530, 960
TAIL = 2.2                        # the end card, added after the last word
ACCENTS = {'red': '#D21C24', 'orange': '#E8641B', 'steel': '#6C9BC4', 'gold': '#D9A441', 'white': '#FFFFFF'}
GRADE = {
    'speaker': "eq=contrast=0.94:saturation=0.72:brightness=-0.05:gamma=0.88,colorbalance=rs=0.05:rm=0.04:bs=-0.05:bm=-0.03,"
               "curves=all='0/0.06 1/0.92',vignette=PI/5.5",
    'speaker_dim': "eq=contrast=0.96:saturation=0.74,colorbalance=rs=0.05:rm=0.04:bs=-0.05:bm=-0.03,"
                   "curves=all='0/0.05 1/0.94',vignette=PI/6",
    'warm': "eq=contrast=0.95:saturation=0.5:brightness=-0.10:gamma=0.8,colorbalance=rs=0.12:rm=0.10:gm=0.03:bs=-0.10:bm=-0.10,"
            "curves=all='0/0.06 1/0.92'",
    'cool': "eq=contrast=0.98:saturation=0.55:brightness=-0.02:gamma=0.95,colorbalance=rs=-0.08:rm=-0.05:bs=0.12:bm=0.08,"
            "curves=all='0/0.05 1/0.92'",
    'end': "eq=contrast=0.98:saturation=0.5:brightness=-0.12:gamma=0.85,colorbalance=rs=-0.08:rm=-0.05:bs=0.12:bm=0.08,"
           "curves=all='0/0.04 1/0.86',vignette=PI/4.5",     # darker and quieter than a cutaway: the name has to read
    'sepia': "eq=contrast=0.96:saturation=0.38:brightness=-0.08:gamma=0.85,colorbalance=rs=0.14:rm=0.12:gm=0.05:bs=-0.12:bm=-0.12,"
             "curves=all='0/0.07 1/0.90',vignette=PI/5",
}
LIMIT = {'S': 24, 'C': 26, 'N': 38}                       # characters a line of each voice may hold


def accent(spec):
    """'epic', 'epic:red', 'epic:#3a7bd5' -> a hex colour that reads on dark footage."""
    m = re.match(r'^epic:(.+)$', str(spec or '').strip().lower())
    v = m.group(1) if m else 'red'
    hexv = ACCENTS.get(v) or (v.upper() if re.match(r'^#[0-9a-f]{6}$', v) else ACCENTS['red'])
    r, g, b = (int(hexv[i:i + 2], 16) for i in (1, 3, 5))
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    if luma < 70:                                         # too dark to read over footage: lift it, keep the hue
        k = 110.0 / max(luma, 10.0)
        r, g, b = (min(255, int(c * k + 20)) for c in (r, g, b))
        if 0.299 * r + 0.587 * g + 0.114 * b < 90:        # black or near it has no hue to keep: white it is
            r = g = b = 255
    return '#%02X%02X%02X' % (r, g, b)


def available():
    try:
        import PIL  # noqa: F401
    except Exception as ex:
        return False, 'Pillow missing: %s' % ex
    for f in ('BodoniModa-Display-Bold.ttf', 'BodoniModa-Regular.ttf', 'Inter-Bold.ttf', 'PinyonScript-Regular.ttf'):
        if not os.path.exists(os.path.join(FONTS, f)):
            return False, 'font missing: ' + f
    return True, ''


# ---------------------------------------------------------------- where the speaker sits
def window(video, tmp):
    """Which 1080x1080 piece of the 1080x1920 cut goes in the square, and how much room the titles have
    above the head and below the chin. Works without a face too (centre crop, standard bands)."""
    win = {'y': 420, 'top_h': 250, 'bot_h': 330, 'dim': False, 'face': False}
    try:
        import cv2
        import numpy as np
        from gfx import GFX, _stills
        det = cv2.FaceDetectorYN.create(os.path.join(GFX, 'face_yunet.onnx'), '', (540, 960), 0.75, 0.3, 20)
        cys, tops, chins, luma = [], [], [], []
        for f in _stills(video, tmp, 12, 540, 960):
            im = cv2.imread(f)
            luma.append(float(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).mean()))
            _, faces = det.detect(im)
            if faces is not None and len(faces):
                x, y, w, h = max(faces, key=lambda r: r[2] * r[3])[:4]
                if w < 70:
                    continue
                cys.append((y + h / 2) * 2)
                tops.append((y - 0.26 * h) * 2)
                chins.append((y + 1.03 * h) * 2)
        win['dim'] = bool(luma) and float(np.median(luma)) < 85
        if len(cys) >= 4:
            y0 = int(min(840, max(0, float(np.median(cys)) - 0.43 * 1080)))
            k = SQ / 1080.0
            head = SQ_Y + (float(np.percentile(tops, 10)) - y0) * k      # on the finished canvas
            chin = SQ_Y + (float(np.percentile(chins, 90)) - y0) * k
            win.update(y=y0 - y0 % 2, face=True,
                       top_h=int(min(330, max(150, head - 14 - TOP_Y))),
                       bot_h=int(min(430, max(170, BOT_Y - chin - 24))))
    except Exception as ex:
        log.warning('epic: face check skipped (%s)', ex)
    return win


# ---------------------------------------------------------------- the plan
def _clean(word):
    w = str(word).strip()
    w = re.sub(r'(?<!\d),|,(?!\d)', '', w)                # commas go, except inside 200,000
    return re.sub(r'[.!?;:"“”…]+', '', w).strip()


def _text(words, a, b, voice):
    parts = []
    for i in range(a, b + 1):
        w = _clean(words[i]['w'])
        if not w:
            continue
        if voice == 'C':
            starts = i == 0 or re.search(r'[.!?]$', str(words[i - 1]['w']).strip())
            if starts and not re.match(r"^I('|’|$)", w):
                w = w[:1].lower() + w[1:]
        parts.append(w)
    s = ' '.join(parts)
    return s if voice == 'C' else s.upper()


def _money(s):
    return bool(MONEY_CLAIM.search(s) or (re.search(r'\d', s) and RATE.search(s)))


def schedule(raw, words, total):
    """The planner's answer -> {'groups': [...], 'beats': [...], 'tagline': str, 'end_q': str}. Every word of
    the video ends up in exactly one title line, in order; anything the planner got wrong is repaired or dropped."""
    n = len(words)
    raw = raw if isinstance(raw, dict) else {}

    def num(v, lo=0, hi=None):
        try:
            return max(lo, min(n - 1 if hi is None else hi, int(v)))
        except Exception:
            return None

    def chunks(a, b, voice):
        """[a, b] as one line, or as several when it is too long for its voice."""
        t = _text(words, a, b, voice)
        if not t:
            return []
        if voice in ('S', 'C') and (len(t) > LIMIT[voice] or _money(t) or (voice == 'S' and CARRIERS.search(t))):
            voice = 'N'
            t = _text(words, a, b, 'N')
        if len(t) <= LIMIT[voice] or a == b:
            return [(a, b, voice)]
        out, s = [], a
        for i in range(a, b + 1):
            if i > s and len(_text(words, s, i, 'N')) > LIMIT['N']:
                out.append((s, i - 1, 'N'))
                s = i
        out.append((s, b, 'N'))
        return out

    groups, cursor = [], 0
    for g in raw.get('groups') or []:
        if not isinstance(g, dict) or cursor >= n:
            continue
        lines = []
        for ln in g.get('lines') or []:
            if not isinstance(ln, dict) or cursor >= n:
                continue
            a, b = num(ln.get('a')), num(ln.get('b'))
            if a is None or b is None or b < cursor:
                continue
            a = max(a, cursor)
            region = ln.get('r') if ln.get('r') in ('top', 'bot', 'mid') else 'bot'
            voice = ln.get('v') if ln.get('v') in ('S', 'N', 'C') else 'N'
            if a > cursor:                                # words the planner skipped: they are still captions
                if a - cursor <= 2:
                    a = cursor
                else:
                    lines += [dict(a=x, b=y, v=v, r=region, hot=False) for x, y, v in chunks(cursor, a - 1, 'N')]
            b = max(a, b)
            for x, y, v in chunks(a, b, voice):
                lines.append(dict(a=x, b=y, v=v, r=region, hot=bool(ln.get('hot')) and v == 'S'))
            cursor = b + 1
        if lines:
            groups.append({'align': g.get('align') if g.get('align') in ('l', 'c', 'r') else 'c', 'lines': lines})
    while cursor < n:                                     # the planner stopped early: plain lines to the end
        lines = []
        while cursor < n and len(lines) < 3:
            b = cursor
            stop = lambda i: bool(re.search(r'[.?!]$', str(words[i]['w']).strip()))
            while (b + 1 < n and not stop(b) and len(_text(words, cursor, b + 1, 'N')) <= 30
                   and words[b + 1]['s'] - words[b]['e'] < 0.45):
                b += 1
            lines.append(dict(a=cursor, b=b, v='N', r='bot', hot=False))
            cursor = b + 1
            if stop(b):
                break                                     # a sentence ends: so does the group
        groups.append({'align': 'c', 'lines': lines})

    # a group holds at most 3 lines in a region, 6 in all, and about 8 seconds: split where it overflows
    split = []
    for g in groups:
        cur, count = [], {}
        for ln in g['lines']:
            over = (count.get(ln['r'], 0) >= 3 or len(cur) >= 6
                    or (cur and words[ln['a']]['s'] - words[cur[0]['a']]['s'] > 8.5))
            if over:
                split.append({'align': g['align'], 'lines': cur})
                cur, count = [], {}
            cur.append(ln)
            count[ln['r']] = count.get(ln['r'], 0) + 1
        if cur:
            split.append({'align': g['align'], 'lines': cur})
    groups = split
    for gi, g in enumerate(groups):
        hot = False
        for ln in g['lines']:
            ln['t'] = max(0.0, words[ln['a']]['s'] - 0.04)
            ln['hot'] = ln['hot'] and not hot
            hot = hot or ln['hot']
        g['t'] = g['lines'][0]['t']
        last_end = words[g['lines'][-1]['b']]['e']
        nxt = words[groups[gi + 1]['lines'][0]['a']]['s'] - 0.04 if gi + 1 < len(groups) else total + 9
        g['clear'] = min(total - 0.04, nxt - 0.02, max(g['lines'][-1]['t'] + 0.3, min(nxt - 0.08, last_end + 0.7)))

    # ---- cutaways
    speech_end = words[-1]['e']
    hold = speech_end - max(5.0, 0.12 * total)            # the close stays on the speaker
    beats = []
    for b in raw.get('broll') or []:
        if not isinstance(b, dict):
            continue
        a, z = num(b.get('a')), num(b.get('b'))
        q = re.sub(r'\s+', ' ', str(b.get('q') or '')).strip()[:60]
        art = re.sub(r'\s+', ' ', str(b.get('art') or '')).strip()[:60]
        if a is None or z is None or z < a or not (broll.allowed(q) or broll.allowed(art)):
            continue
        if CARRIERS.search(q + ' ' + art):
            continue
        t0, t1 = words[a]['s'] - 0.06, words[z]['e'] + 0.12
        t1 = min(max(t1, t0 + 1.5), t0 + 4.0)
        if t0 < 2.0 or t1 > hold:
            continue
        beats.append({'t0': t0, 't1': t1, 'q': q if broll.allowed(q) else '', 'art': art if broll.allowed(art) else '',
                      'grade': b.get('grade') if b.get('grade') in ('warm', 'cool') else 'warm',
                      'shows': re.sub(r'\s+', ' ', str(b.get('shows') or q or art)).strip()[:80],
                      'said': ' '.join(str(w['w']).strip() for w in words[a:z + 1])})
    beats.sort(key=lambda b: b['t0'])
    kept, on_air = [], 0.0
    for b in beats:
        if len(kept) >= max(1, int(total / 6.0)):
            break
        if kept:
            gap = b['t0'] - kept[-1]['t1']
            if gap < 1.0:                                 # too close to stand apart: run it straight on, or let it go
                run0 = kept[-1]['t0']
                j = len(kept) - 1
                while j > 0 and kept[j]['t0'] - kept[j - 1]['t1'] < 0.01:
                    j -= 1
                    run0 = kept[j]['t0']
                b['t0'] = kept[-1]['t1']
                if b['t1'] - b['t0'] < 1.5 or b['t1'] - run0 > 7.6:
                    continue
        if on_air + (b['t1'] - b['t0']) > 0.45 * total:
            continue
        kept.append(b)
        on_air += b['t1'] - b['t0']
    beats = kept
    # cut on the word, and let a cutaway and the titles over it leave together
    times = [ln['t'] for g in groups for ln in g['lines']]
    for i, b in enumerate(beats):
        near = min(times, key=lambda t: abs(t - b['t0']))
        prev = beats[i - 1] if i else None
        joined = prev is not None and b['t0'] - prev['t1'] < 0.01
        if abs(near - b['t0']) <= 0.35 and b['t1'] - near >= 1.5:
            if joined and near - prev['t0'] >= 1.5:
                prev['t1'] = b['t0'] = near               # move the join itself onto the word
            elif not joined and (prev is None or near >= prev['t1']):
                b['t0'] = near
        nxt0 = beats[i + 1]['t0'] if i + 1 < len(beats) else 1e9
        for g in groups:
            if abs(g['clear'] - b['t1']) <= 0.6 and 1.5 <= g['clear'] - b['t0'] <= 4.6 and g['clear'] <= nxt0 + 0.3:
                if i + 1 < len(beats) and beats[i + 1]['t0'] - b['t1'] < 0.01:
                    if beats[i + 1]['t1'] - g['clear'] < 1.5:
                        break                             # would squeeze the next cutaway too short
                    beats[i + 1]['t0'] = g['clear']
                b['t1'] = g['clear']
                break

    end = raw.get('end') if isinstance(raw.get('end'), dict) else {}
    tag = re.sub(r'[^A-Za-z0-9\' -]', '', str(end.get('tagline') or '')).strip().upper()
    if not (1 <= len(tag.split()) <= 5 and len(tag) <= 28) or _money(tag) or CARRIERS.search(tag):
        tag = ''
    end_q = re.sub(r'\s+', ' ', str(end.get('q') or '')).strip()[:60]
    return {'groups': groups, 'beats': beats, 'tagline': tag,
            'end_q': end_q if broll.allowed(end_q) else 'foggy mountain road sunrise'}


def _covered(beats, t0, t1):
    """True when cutaways (one, or several running straight on) fill the picture from t0 to t1."""
    at = t0 + 0.06
    for b in sorted((b for b in beats if b.get('file')), key=lambda b: b['t0']):
        if b['t0'] <= at and b['t1'] > at - 0.06:
            at = max(at, b['t1'] + 0.06)
    return at >= t1


def settle(plan):
    """After the footage is in: a line may sit in the middle of the picture only while a cutaway covers
    it from the moment it appears until its group clears. Anything else moves off the speaker's face."""
    moved = 0
    for g in plan['groups']:
        for ln in g['lines']:
            if ln['r'] != 'mid':
                continue
            if _covered(plan['beats'], ln['t'], g['clear']):
                continue
            n_bot = sum(1 for x in g['lines'] if x['r'] == 'bot')
            ln['r'] = 'bot' if n_bot < 3 else 'top'
            moved += 1
    return moved


# ---------------------------------------------------------------- footage
def fill(plan, tmp, pick=None, end_card=True):
    """Find a clip for every cutaway (and the end card). `pick(items)` looks at each beat's numbered
    thumbnail strip and answers with the number to use, 0 for none; without it the first film clip is
    taken, and paintings are never used unlooked-at. Beats left without a clip are dropped."""
    jobs = [dict(b, need=b['t1'] - b['t0']) for b in plan['beats']]
    if end_card:
        jobs.append({'q': plan['end_q'], 'art': '', 'shows': 'quiet closing shot: ' + plan['end_q'], 'said': '(end card)',
                     'need': TAIL, 'end': True})
    for i, j in enumerate(jobs):
        j['cands'] = broll.find(j['q'], 'film', j['need']) if j.get('q') else []
        if not j['cands'] and j.get('art'):
            j['cands'] = broll.find(j['art'], 'art', j['need'])
        if j['cands']:
            j['sheet'] = broll.sheet(j['cands'], os.path.join(tmp, 'pick_%02d.jpg' % i))
    asked = [j for j in jobs if j['cands']]
    choice = None
    if pick and asked:
        try:
            choice = pick(asked)
        except Exception as ex:
            log.warning('epic: the clip picker failed (%s); taking first results', ex)
    used = set()
    for k, j in enumerate(asked):
        order = []
        if choice is not None and k < len(choice):
            c = choice[k]
            if isinstance(c, int) and 1 <= c <= len(j['cands']):
                order = [j['cands'][c - 1]]
            # 0 or nonsense from a picker that did answer: it looked and said no
        else:
            order = [c for c in j['cands'] if c.get('kind') != 'art']
        for c in order:
            if c['key'] in used:
                continue
            try:
                rec = broll.take(c, j.get('q') or j.get('art') or '')
            except Exception as ex:
                log.warning('epic: could not fetch %s (%s)', c['key'], ex)
                continue
            used.add(c['key'])
            j['clip'] = rec
            break
    beats, end_clip = [], None
    for j in jobs:
        if j.get('end'):
            end_clip = j.get('clip')
            continue
        if j.get('clip'):
            b = {k: j[k] for k in ('t0', 't1', 'q', 'art', 'grade', 'shows', 'said')}
            b.update(file=j['clip']['file'], rec=j['clip'], secs=j['clip'].get('secs', broll.KEEP_S),
                     grade='sepia' if j['clip'].get('kind') == 'art' else j['grade'])
            beats.append(b)
    dropped = len(plan['beats']) - len(beats)
    plan['beats'] = beats
    plan['end_clip'] = end_clip
    return dropped


# ---------------------------------------------------------------- type
def _font(v, size):
    from PIL import ImageFont
    name = {'S': 'BodoniModa-Display-Bold.ttf', 'E': 'BodoniModa-Regular.ttf', 'N': 'Inter-Bold.ttf',
            'C': 'PinyonScript-Regular.ttf'}[v]
    return ImageFont.truetype(os.path.join(FONTS, name), size)


def _raw(text, v, size, col, track=0.0, sw=0):
    from PIL import Image, ImageDraw
    f = _font(v, size)
    pad = 40 + sw
    if track:
        ws = [f.getlength(c) + track for c in text]
        w = int(sum(ws)) + 2 * pad
    else:
        w = int(f.getlength(text)) + 2 * pad
    im = Image.new('RGBA', (w, int(size * 1.7) + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if track:
        x = pad
        for c, cw in zip(text, ws):
            d.text((x, pad), c, font=f, fill=col)
            x += cw
    else:
        d.text((pad, pad), text, font=f, fill=col, stroke_width=sw, stroke_fill=col)
    return im.crop(im.getbbox())


def _item(text, v, col, cap_h):
    from PIL import Image
    if v == 'S':                                          # tall condensed serif capitals
        im = _raw(text, 'S', 300, col, sw=2)
        im = im.resize((max(1, int(im.width * 0.58)), im.height), Image.LANCZOS)
        k = min(1000.0 / im.width, float(cap_h) / im.height)
        return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
    if v == 'N':                                          # small bold sans capitals
        im = _raw(text, 'N', 44, col, track=0.4)
        return im.resize((1000, int(im.height * 1000 / im.width)), Image.LANCZOS) if im.width > 1000 else im
    if v == 'C':                                          # lower-case script
        im = _raw(text, 'C', 112, col, sw=1)
        return im.resize((960, int(im.height * 960 / im.width)), Image.LANCZOS) if im.width > 960 else im
    return _raw(text, 'E', 46, col, track=14)             # the end card's spaced-out tagline


GAP = {'S': 14, 'N': 14, 'C': 4, 'E': 26}
CAP_H = {'top': 175, 'bot': 190, 'mid': 320}


def _layout(align, items, win):
    """items: [(t, text, voice, colour, region)] -> [(index, image, x, y)] on the 1080x1920 canvas."""
    from PIL import Image
    placed = []
    for region in ('top', 'bot', 'mid'):
        its = [(i, it) for i, it in enumerate(items) if it[4] == region]
        if not its:
            continue
        room = {'top': win['top_h'], 'bot': win['bot_h'], 'mid': 760}[region]
        scale = 1.0
        for _ in range(4):                                # shrink the whole stack until it fits its band
            ims = [(i, _item(it[1], it[2], it[3], CAP_H[region] * scale), it[2]) for i, it in its]
            if scale < 1.0:
                ims = [(i, im if v == 'S' else im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))),
                                                         Image.LANCZOS), v) for i, im, v in ims]
            H = sum(im.height for _, im, _ in ims) + sum(GAP[v] for _, _, v in ims[1:])
            if H <= room or scale <= 0.62:
                break
            scale = max(0.62, scale * room / float(H) * 0.98)
        y = {'top': TOP_Y, 'bot': BOT_Y - H, 'mid': MID_Y - H // 2}[region]
        for k, (i, im, v) in enumerate(ims):
            if k:
                y += GAP[v]
            a = 'c' if (v == 'C' and align == 'c') else align
            x = {'l': 56, 'c': (1080 - im.width) // 2, 'r': 1080 - 56 - im.width}[a]
            if v == 'C' and align != 'c':
                x += 60 if align == 'l' else -60
            placed.append((i, im, int(x), int(y)))
            y += im.height
    return placed


def _state(placed, items, t):
    from PIL import Image, ImageFilter
    cv = Image.new('RGBA', (1080, 1920), (0, 0, 0, 0))
    for i, im, x, y in placed:
        if items[i][0] <= t + 1e-6:
            cv.alpha_composite(im, (x, y))
    if cv.getbbox() is None:
        return cv
    a = cv.split()[3].filter(ImageFilter.GaussianBlur(9)).point(lambda p: int(p * 0.6))
    sh = Image.new('RGBA', cv.size, (0, 0, 0, 0))
    sh.putalpha(a)
    sh.alpha_composite(cv)
    return sh


def titles(plan, words, win, tmp, colour, brand, total):
    """Every title state as a PNG plus the list ffmpeg plays them from. Returns (list path, states)."""
    from PIL import Image, ImageDraw
    d = os.path.join(tmp, 'epic_titles')
    os.makedirs(d, exist_ok=True)
    W = '#FFFFFF'
    comps = []
    for g in plan['groups']:
        items = [(ln['t'], _text(words, ln['a'], ln['b'], ln['v']), ln['v'], colour if ln['hot'] else W, ln['r'])
                 for ln in g['lines']]
        comps.append((g['clear'], g['align'], [it for it in items if it[1]]))
    if brand or plan['tagline']:                          # the end card
        items = []
        if brand:
            items.append((total, brand.upper(), 'S', colour, 'mid'))
        if plan['tagline']:
            items.append((total, plan['tagline'], 'E', W, 'mid'))
        comps.append((total + TAIL + 1, 'c', items))
    snap = lambda t: round(t * FPS) / float(FPS)
    blank = os.path.join(d, 'blank.png')
    Image.new('RGBA', (1080, 1920), (0, 0, 0, 0)).save(blank)
    events, n = [(0.0, blank)], 0
    for clear, align, items in comps:
        if not items:
            continue
        pl = _layout(align, items, win)
        for t in sorted(set(it[0] for it in items)):
            fn = os.path.join(d, 't%03d.png' % n)
            _state(pl, items, t).save(fn, compress_level=1)
            events.append((snap(t), fn))
            n += 1
        events.append((snap(clear), blank))
    events.sort(key=lambda e: e[0])
    out = []
    for (t, fn), (t2, _) in zip(events, events[1:] + [(total + TAIL + 2, None)]):
        if t2 - t > 0:
            out.append("file '%s'\nduration %.5f" % (fn, t2 - t))
    out.append("file '%s'" % events[-1][1])
    lst = os.path.join(d, 'titles.txt')
    open(lst, 'w').write('\n'.join(out) + '\n')
    # the rounded frame: black everywhere except the square
    S = 4
    m = Image.new('L', (1080 * S, 1920 * S), 255)
    ImageDraw.Draw(m).rounded_rectangle((SQ_X * S, SQ_Y * S, (SQ_X + SQ) * S, (SQ_Y + SQ) * S), RADIUS * S, fill=0)
    fr = Image.new('RGBA', (1080, 1920), (0, 0, 0, 255))
    fr.putalpha(m.resize((1080, 1920), Image.LANCZOS))
    fr.save(os.path.join(d, 'frame.png'))
    return lst, n


# ---------------------------------------------------------------- picture
def build(cut, plan, win, lst, out, total):
    frame = os.path.join(os.path.dirname(lst), 'frame.png')
    end = total + TAIL
    cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-nostats', '-y', '-i', cut]
    g0 = GRADE['speaker_dim' if win['dim'] else 'speaker']
    fc = [f"[0:v]fps={FPS},tpad=stop_mode=clone:stop_duration={TAIL + 0.5:.2f},crop=1080:1080:0:{win['y']},{g0}[m0]"]
    clips = [(b['t0'], b['t1'], b['file'], b.get('secs', broll.KEEP_S), b['grade']) for b in plan['beats']]
    if plan.get('end_clip'):
        clips.append((total, end + 0.3, plan['end_clip']['file'], plan['end_clip'].get('secs', broll.KEEP_S), 'end'))
    for i, (a, b, f, secs, grade) in enumerate(clips, 1):
        off = max(0.0, min(0.5, secs - (b - a) - 0.3))
        cmd += ['-ss', '%.2f' % off, '-t', '%.3f' % (b - a + 0.2), '-i', f]
        fc.append(f"[{i}:v]fps={FPS},scale=1080:1080,setsar=1,{GRADE[grade]},setpts=PTS-STARTPTS+{a:.4f}/TB[b{i}]")
        fc.append(f"[m{i - 1}][b{i}]overlay=enable='between(t,{a:.4f},{b - 0.001:.4f})':eof_action=pass[m{i}]")
    n = len(clips)
    cmd += ['-loop', '1', '-i', frame, '-f', 'concat', '-safe', '0', '-i', lst]
    dark = '' if plan.get('end_clip') else f"drawbox=enable='gte(t,{total:.4f})':color=black:t=fill,"
    fc.append(f"[m{n}]{dark}noise=alls=9:allf=t+u,scale={SQ}:{SQ}:flags=lanczos,pad=1080:1920:{SQ_X}:{SQ_Y}:black[sq]")
    fc.append(f"[sq][{n + 1}:v]overlay=shortest=0[fr]")
    fc.append(f"[{n + 2}:v]fps={FPS},format=rgba[tt]")
    fc.append("[fr][tt]overlay=eof_action=repeat,format=yuv420p[v]")
    fc.append(f"[0:a]apad=pad_dur={TAIL + 0.5:.2f},afade=t=out:st={max(0.0, total - 0.12):.3f}:d=0.12[a]")
    cmd += ['-filter_complex', ';'.join(fc), '-map', '[v]', '-map', '[a]', '-t', '%.3f' % end, '-r', str(FPS),
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '22',   # film grain is costly to store: 22 keeps it at about 9 Mbit/s
            '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart', out]
    subprocess.run(cmd, check=True)
    return out


def lay_on(cut, raw, words, total, out_path, tmp, spec='epic', brand='', pick=None):
    """The whole Epic pass over a finished clean cut. Returns what was built."""
    if not words:
        raise ValueError('no words to set')
    colour = accent(spec)
    plan = schedule(raw, words, total)
    planned = len(plan['beats'])
    dropped = fill(plan, tmp, pick)
    moved = settle(plan)
    win = window(cut, tmp)
    lst, states = titles(plan, words, win, tmp, colour, brand, total)
    build(cut, plan, win, lst, out_path, total)
    recs = []
    for b in plan['beats']:
        recs.append(dict(b['rec'], shows=b['shows'], t0=b['t0'], t1=b['t1']))
    if plan.get('end_clip'):
        recs.append(dict(plan['end_clip'], shows='end card', t0=total, t1=total + TAIL))
    return {'out': out_path, 'groups': len(plan['groups']), 'lines': sum(len(g['lines']) for g in plan['groups']),
            'states': states, 'planned': planned, 'beats': len(plan['beats']), 'dropped': dropped, 'moved': moved,
            'end_clip': bool(plan.get('end_clip')), 'tagline': plan['tagline'], 'colour': colour,
            'face': win['face'], 'credits': broll.credits(recs), 'plan': plan,
            'sources': sorted(set(r['src'] for r in recs))}
