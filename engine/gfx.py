"""Graphics Box (Style 01): animated boxes that spell out the point, landing on the spoken word.

Used by camera mode ("Speaking To Your Audience") when the agent picks GRAPHICS BOX. The cut is made
first, exactly as before; this module then lays the boxes over the finished cut:

  zone      where a box can sit without covering the speaker (above the head, else below the chin)
  backdrop  a blurred still of the real background, so each box looks frosted
  schedule  turns the planner's word numbers into exact times on the cut
  frames    draws every frame of every box in a headless browser (gfx/scenes.html)
  composite lays the frames on the cut; the sound is copied through untouched

Everything here is optional equipment: if the browser or the face finder is missing, or a video
gives no safe place for a box, available()/zone() say so and the engine delivers the clean cut.
"""
import json, os, re, subprocess, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
GFX = os.path.join(HERE, 'gfx')
FPS = 30
TOP_Y = 215                      # below Instagram's top bar
BOTTOM_LIMIT = 1490              # above Instagram's caption and buttons
MAX_SECONDS = 180                # longer talks get the clean cut only
EMOJI = sorted(f[:-4] for f in os.listdir(os.path.join(GFX, 'emoji')) if f.endswith('.png')) \
    if os.path.isdir(os.path.join(GFX, 'emoji')) else []
CARRIERS = re.compile(r'\b(aig|corebridge|mutual of omaha|gtl|guaranteed trust|americo|aetna|cvs|royal neighbors|'
                      r'transamerica|foresters|gerber|colonial penn|liberty bankers|sbli|prosperity|aflac|'
                      r'american amicable|occidental|cica|globe life|lincoln heritage|senior life|ethos)\b', re.I)
MONEY_CLAIM = re.compile(r"\$|\b\d[\d,.]*\s?(k\b|grand\b)|\b(dollars?|bucks)\b|six[- ]figures?|"
                         r"\b(income|commissions?|earn(ed|ings|s)?|salary|paychecks?)\b", re.I)
RATE = re.compile(r"\b(a|an|per|every|each)\s+(hour|day|week|month|year)\b", re.I)   # "5,000 a week" is an income claim with the $ left off


def available():
    """(ok, why). The browser and the face finder are installed separately from the rest of the engine."""
    try:
        import playwright.sync_api  # noqa: F401
        import cv2  # noqa: F401
    except Exception as ex:
        return False, 'not installed: %s' % ex
    if not os.path.isfile(os.path.join(GFX, 'scenes.html')):
        return False, 'gfx/scenes.html is missing'
    return True, ''


# ---------------------------------------------------------------- where a box can go
def _stills(video, tmp, n, w, h):
    dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', video],
                               capture_output=True, text=True).stdout.strip() or 0)
    out = []
    for i in range(n):
        f = os.path.join(tmp, '_still%02d.png' % i)
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-ss', '%.2f' % (dur * (i + 0.5) / n), '-i', video,
                        '-frames:v', '1', '-vf', 'scale=%d:%d' % (w, h), '-y', f], check=True)
        out.append(f)
    return out


def zone(video, tmp):
    """The band a box may use: {'top', 'maxH', 'place'} in 1080x1920 pixels, or None when the speaker
    leaves no safe room. The face is found on a dozen stills (OpenCV's YuNet model, shipped in gfx/); the box has to clear the highest the head
    ever gets (and, when it goes underneath, the lowest the chin gets)."""
    import cv2
    import numpy as np
    det = cv2.FaceDetectorYN.create(os.path.join(GFX, 'face_yunet.onnx'), '', (540, 960), 0.75, 0.3, 20)
    tops, chins = [], []
    for f in _stills(video, tmp, 12, 540, 960):
        _, faces = det.detect(cv2.imread(f))
        if faces is not None and len(faces):
            x, y, w, h = max(faces, key=lambda r: r[2] * r[3])[:4]
            if w < 70:
                continue                                  # a face on a poster or a phone screen, not the speaker
            tops.append((y - 0.26 * h) * 2)              # the face box starts at the forehead; the hair sits above it
            chins.append((y + 1.03 * h) * 2)
    if len(tops) < 4:
        return None                                       # nobody found often enough to trust
    head = float(np.percentile(tops, 10))
    chin = float(np.percentile(chins, 90))
    room = head - 34 - TOP_Y
    if room >= 230:
        return {'top': TOP_Y, 'maxH': int(min(room, 620)), 'place': 'top', 'head': int(head)}
    top = int(max(chin + 70, 1000))
    if BOTTOM_LIMIT - top >= 260:
        return {'top': top, 'maxH': int(min(BOTTOM_LIMIT - top, 520)), 'place': 'bottom', 'head': int(head)}
    return None


def backdrop(video, tmp, z):
    """A blurred median of five stills, lined up behind each box so busy backgrounds do not fight the
    text. A hand-held or walking shot has no steady background: then the box gets a plain tone of
    the same colour instead. Returns (png path or None, '#rrggbb')."""
    import numpy as np
    from PIL import Image, ImageFilter
    ims = [np.asarray(Image.open(f).convert('RGB')).astype(np.float32) for f in _stills(video, tmp, 5, 1080, 1920)]
    st = np.stack(ims)
    med = np.median(st, axis=0)
    band = slice(max(0, z['top'] - 20), min(1920, z['top'] + z['maxH'] + 20))
    drift = float(np.mean(np.abs(st[:, band] - med[band])))
    tone = '#%02x%02x%02x' % tuple(int(v) for v in med[band].reshape(-1, 3).mean(axis=0))
    if drift > 16.0:
        return None, tone
    out = os.path.join(tmp, 'backdrop.png')
    Image.fromarray(med.astype('uint8')).filter(ImageFilter.GaussianBlur(26)).save(out)
    return out, tone


# ---------------------------------------------------------------- the planner's answer -> timed scenes
def _txt(v, limit):
    s = re.sub(r'\s+', ' ', str(v if v is not None else '')).strip()
    s = re.sub(r'[<>\\]', '', s)
    return s[:limit].strip()


def _plain(v, limit):
    return re.sub(r'[{}]', '', _txt(v, limit))


def _emo(v, default=None):
    name = re.sub(r'[^a-z0-9_]', '', str(v or '').lower().replace(' ', '_').replace('-', '_'))
    return name if name in EMOJI else default


def _norm(w):
    return re.sub(r'[^a-z0-9]', '', str(w).lower())


def schedule(raw, words, total):
    """Validate the planner's scenes and put them on the clock.

    `words` are the words of the finished cut [{'w','s','e'}] in output seconds; the planner points at
    them by number. Anything malformed, out of order, off-limits or too crowded is dropped - a missing
    box is fine, a wrong one is not. Returns the list scenes.html builds from."""
    n = len(words)

    def at(i):
        try:
            i = int(i)
        except (TypeError, ValueError):
            return None
        return float(words[i]['s']) if 0 <= i < n else None

    def idx(i):
        try:
            i = int(i)
        except (TypeError, ValueError):
            return None
        return i if 0 <= i < n else None

    built = []
    for sc in raw if isinstance(raw, list) else []:
        if not isinstance(sc, dict):
            continue
        typ = str(sc.get('type', ''))
        start = idx(sc.get('start'))
        if start is None:
            continue
        o = {'type': typ, 'label': _plain(sc.get('label'), 26).upper(),
             'dot': sc.get('dot') if sc.get('dot') in ('red', 'yellow') else 'green'}
        marks = []                                        # every moment something lands, for ordering and length

        def land(i):
            t = at(i)
            if t is not None and idx(i) >= start:
                marks.append(t)
                return t
            return None

        cn = sc.get('corner') if isinstance(sc.get('corner'), dict) else None
        if cn and _emo(cn.get('emoji')):
            t = land(cn.get('on'))
            if t is not None:
                o['corner'] = {'emoji': _emo(cn.get('emoji')), 'at': t}
        ok = False
        if typ == 'headline':
            lines = []
            for ln in (sc.get('lines') or [])[:3]:
                if not isinstance(ln, dict):
                    continue
                text = _plain(ln.get('text'), 26)
                i = idx(ln.get('on'))
                t = land(ln.get('on'))
                if not text or t is None:
                    continue
                L = {'text': text, 'tone': ln.get('tone') if ln.get('tone') in ('green', 'red', 'yellow') else 'white',
                     'size': ln.get('size') if ln.get('size') in ('s', 'm', 'l', 'xl', 'xxl') else 'm', 'at': t}
                tw = [_norm(x) for x in text.split()]
                if len(tw) > 1 and [_norm(w['w']) for w in words[i:i + len(tw)]] == tw:
                    L['ats'] = [float(w['s']) for w in words[i:i + len(tw)]]     # said word for word: each pops on its own
                    marks.append(L['ats'][-1])
                lines.append(L)
            if lines:
                o['lines'] = lines
                ft = sc.get('footer') if isinstance(sc.get('footer'), dict) else None
                if ft and _txt(ft.get('text'), 34):
                    t = land(ft.get('on'))
                    if t is not None:
                        o['footer'] = {'text': _txt(ft.get('text'), 34), 'at': t}
                ok = True
        elif typ == 'checklist':
            items = []
            for it in (sc.get('items') or [])[:4]:
                if not isinstance(it, dict):
                    continue
                text, t = _plain(it.get('text'), 28), land(it.get('on'))
                if text and t is not None:
                    I = {'text': text, 'at': t}
                    if _plain(it.get('tag'), 10):
                        I['tag'] = _plain(it.get('tag'), 10).upper()
                    elif _emo(it.get('emoji')):
                        I['emoji'] = _emo(it.get('emoji'))
                    items.append(I)
            if len(items) >= 2:
                o['items'] = items
                o['style'] = 'fail' if sc.get('style') == 'fail' else 'tick'
                if o['style'] == 'fail' and o['dot'] == 'green':
                    o['dot'] = 'red'
                ok = True
        elif typ == 'tiles':
            tiles = []
            for tl in (sc.get('tiles') or [])[:3]:
                if not isinstance(tl, dict):
                    continue
                cap, t, e = _plain(tl.get('caption'), 18), land(tl.get('on')), _emo(tl.get('emoji'), 'sparkles')
                if cap and t is not None:
                    tiles.append({'emoji': e, 'caption': cap.upper(), 'at': t,
                                  'mark': tl.get('mark') if tl.get('mark') in ('ok', 'x') else 'none'})
            if len(tiles) >= 2:
                o['tiles'] = tiles
                ok = True
        elif typ == 'versus':
            a, b = sc.get('left'), sc.get('right')
            if isinstance(a, dict) and isinstance(b, dict):
                ta, tb = land(a.get('on')), land(b.get('on'))
                if ta is not None and tb is not None and tb > ta and _plain(a.get('caption'), 18) and _plain(b.get('caption'), 18):
                    o['left'] = {'emoji': _emo(a.get('emoji'), 'cross_mark'), 'caption': _plain(a.get('caption'), 18).upper(), 'at': ta}
                    o['right'] = {'emoji': _emo(b.get('emoji'), 'check_mark_button'), 'caption': _plain(b.get('caption'), 18).upper(), 'at': tb}
                    ok = True
        elif typ == 'search':
            q, t0, t1 = _plain(sc.get('query'), 42), land(sc.get('on')), at(sc.get('until'))
            if q and t0 is not None:
                o['query'] = q
                o['at'] = t0
                o['end'] = max(t0 + 0.6, min(t1 if t1 is not None and t1 > t0 else t0 + 1.6, t0 + 3.0))
                marks.append(o['end'])
                rs = sc.get('result') if isinstance(sc.get('result'), dict) else None
                if rs and _plain(rs.get('text'), 28):
                    t = land(rs.get('on'))
                    if t is not None:
                        o['result'] = {'text': _plain(rs.get('text'), 28), 'tone': 'red' if rs.get('tone') == 'red' else 'green',
                                       'emoji': _emo(rs.get('emoji')), 'at': max(t, o['end'] + 0.15)}
                ok = True
        elif typ == 'stat':
            t = land(sc.get('on'))
            m = re.fullmatch(r'\d{1,7}(\.\d{1,2})?', str(sc.get('value', '')).replace(',', '').strip())
            if t is not None and m:
                o.update({'value': m.group(0), 'prefix': _plain(sc.get('prefix'), 2), 'suffix': _plain(sc.get('suffix'), 6),
                          'caption': _txt(sc.get('caption'), 34), 'at': t,
                          'tone': sc.get('tone') if sc.get('tone') in ('red', 'yellow') else 'green'})
                marks.append(t + 0.8)
                ok = not RATE.search(o['caption'])
        elif typ == 'comment':
            kw, t = re.sub(r'[^A-Za-z0-9 ]', '', _plain(sc.get('keyword'), 14)).upper(), land(sc.get('on'))
            if kw and t is not None:
                o.update({'keyword': kw, 'at': t, 'label': o['label'] or 'COMMENTS'})
                if sc.get('reply'):
                    o['reply'] = {'text': _plain(sc.get('reply') if isinstance(sc.get('reply'), str) else 'Check your DMs', 22),
                                  'at': t + 1.5}
                    marks.append(t + 1.9)
                ok = True
        if not ok or not marks:
            continue
        pill = sc.get('pill') if isinstance(sc.get('pill'), dict) else None
        if typ in ('tiles', 'versus') and pill and _plain(pill.get('text'), 30):
            t = land(pill.get('on'))
            if t is not None:
                o['pill'] = {'text': _plain(pill.get('text'), 30), 'emoji': _emo(pill.get('emoji')), 'at': t,
                             'tone': 'red' if pill.get('tone') == 'red' else 'green'}
        said = []                                         # every piece of text this box would show

        def collect(v):
            if isinstance(v, str):
                said.append(v)
            elif isinstance(v, dict):
                for x in v.values():
                    collect(x)
            elif isinstance(v, list):
                for x in v:
                    collect(x)
        collect(o)
        text_all = ' | '.join(said)
        if CARRIERS.search(text_all) or MONEY_CLAIM.search(text_all):
            continue                                      # no carrier names and no money figures in a graphic, ever
        o['_start'] = float(words[start]['s'])
        o['_first'], o['_last'] = min(marks), max(marks)
        built.append(o)

    built.sort(key=lambda s: s['_start'])
    out = []
    for k, o in enumerate(built):
        nxt = built[k + 1]['_start'] - 0.10 if k + 1 < len(built) else None
        t_in = max(0.0, min(o['_start'], o['_first']) - 0.10)
        if out:
            t_in = max(t_in, out[-1]['out'] + 0.07)       # never two boxes at once
        t_out = o['_last'] + 2.8                          # long enough to read, then out of the way
        if nxt is not None:
            t_out = min(t_out, nxt - 0.07)
        hold_to_end = nxt is None and total - o['_last'] < 6.0
        if hold_to_end:
            t_out = total + 0.3
        t_out = min(t_out, total + 0.3)
        t_in = round(t_in * FPS) / FPS
        t_out = round(t_out * FPS) / FPS
        if o['_first'] < t_in - 0.02 or o['_last'] > t_out - 0.6 or t_out - t_in < 1.6:
            if nxt is not None and built[k + 1]['_start'] < o['_last']:
                continue                                  # the next box starts before this one has landed: drop this one
            if t_out - t_in < 1.6 or o['_first'] < t_in - 0.02:
                continue
        o = {key: v for key, v in o.items() if not key.startswith('_')}
        o.update({'id': 's%d' % (len(out) + 1), 'in': t_in, 'out': t_out})
        if hold_to_end:
            o['nofade'] = True
        out.append(o)
    return out


# ---------------------------------------------------------------- drawing and laying on
def frames(scenes, z, bg, tone, accent, initials, tmp, total):
    """Draw every frame of every box. Returns (kept scenes, clip rect, frames dir).
    A box that will not fit the room above the speaker even at its smallest is left out."""
    from playwright.sync_api import sync_playwright
    out = os.path.join(tmp, 'gfx_frames')
    os.makedirs(out, exist_ok=True)
    for sc in scenes:
        if sc.get('reply'):
            sc['reply']['initials'] = initials
            sc['reply']['who'] = 'me'
    plan = {'accent': accent, 'backdrop': ('file://' + bg) if bg else None, 'tone': tone,
            'zone': {'top': z['top'], 'maxH': z['maxH']}, 'scenes': scenes}
    y0 = max(0, z['top'] - 50)
    clip = {'x': 0, 'y': y0, 'width': 1080, 'height': min(1920 - y0, z['maxH'] + 120)}
    kept = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(args=['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'])
        try:
            page = b.new_page(viewport={'width': 1080, 'height': 1920}, device_scale_factor=1)
            page.goto('file://' + os.path.join(GFX, 'scenes.html'))
            # fonts load only when asked for, and every size on the page is measured against them
            page.evaluate("""() => Promise.all(['600','700','800','900'].map(w => document.fonts.load(w + ' 40px Pop'))
                                .concat(['400','500'].map(w => document.fonts.load(w + ' 24px Mono'))))""")
            fonts_ok = page.evaluate("() => [document.fonts.check('900 80px Pop'), document.fonts.check('500 24px Mono')]")
            report = {r['id']: r for r in page.evaluate('p => window.build(p)', plan)}
            page.evaluate('() => Promise.all([...document.images].map(i => i.decode().catch(() => 0)))')
            for sc in scenes:
                if not report.get(sc['id'], {}).get('ok'):
                    continue
                d = os.path.join(out, sc['id'])
                os.makedirs(d, exist_ok=True)
                end = min(sc['out'], total)
                n = max(1, int(round((end - sc['in']) * FPS)))
                last_sig, last_file = None, None
                for f in range(n):
                    t = sc['in'] + f / FPS
                    page.evaluate('([id, t]) => window.seek(id, t)', [sc['id'], t])
                    sig = page.evaluate('id => window.sig(id)', sc['id'])
                    path = os.path.join(d, '%05d.png' % f)
                    if sig == last_sig and last_file:
                        os.link(last_file, path)          # nothing moved: the same picture again
                    else:
                        page.screenshot(path=path, clip=clip, omit_background=True)
                        last_sig, last_file = sig, path
                kept.append(dict(sc, frames=n, scale=report[sc['id']]['scale']))
        finally:
            b.close()
    return kept, clip, out, fonts_ok


def composite(cut, kept, clip, frames_dir, out_path):
    """Lay each box's frames on the cut at its start time. The picture is encoded once more; the sound
    is copied through bit for bit, and the output stops on the cut's own last frame."""
    inputs, parts, chain, prev = ['-i', cut], [], [], '[0:v]'
    for k, sc in enumerate(kept):
        inputs += ['-framerate', str(FPS), '-i', os.path.join(frames_dir, sc['id'], '%05d.png')]
        parts.append('[%d:v]format=rgba,setpts=PTS-STARTPTS+%.4f/TB[g%d]' % (k + 1, sc['in'], k))
        nxt = '[v%d]' % k if k < len(kept) - 1 else '[vout]'
        chain.append('%s[g%d]overlay=0:%d:eof_action=pass:repeatlast=0%s' % (prev, k, clip['y'], nxt))
        prev = nxt
    nf = subprocess.run(['ffprobe', '-v', 'error', '-count_packets', '-select_streams', 'v:0', '-show_entries',
                         'stream=nb_read_packets', '-of', 'csv=p=0', cut], capture_output=True, text=True).stdout.strip()
    lim = ['-frames:v', nf] if nf.isdigit() else []
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error'] + inputs + lim + [
        '-filter_complex', ';'.join(parts + chain), '-map', '[vout]', '-map', '0:a',
        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '19', '-pix_fmt', 'yuv420p', '-r', str(FPS),
        '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709',
        '-c:a', 'copy', '-movflags', '+faststart', '-y', out_path], check=True)
    return out_path


def lay_on(cut, raw_scenes, words, total, out_path, tmp, accent='#006900', initials=''):
    """The whole graphics pass. Returns {'out', 'boxes', 'place', 'frosted', 'dropped'} or raises /
    returns None-like reasons through ValueError when there is nothing safe to add."""
    z = zone(cut, tmp)
    if z is None:
        raise ValueError('no clear room above or below the speaker for a box')
    scenes = schedule(raw_scenes, words, total)
    if not scenes:
        raise ValueError('the plan had no usable boxes')
    bg, tone = backdrop(cut, tmp, z)
    kept, clip, fdir, fonts_ok = frames(scenes, z, bg, tone, accent, initials, tmp, total)
    if not kept:
        raise ValueError('no box fits the room above the speaker')
    composite(cut, kept, clip, fdir, out_path)
    shutil.rmtree(fdir, ignore_errors=True)
    return {'out': out_path, 'boxes': len(kept), 'place': z['place'], 'frosted': bool(bg), 'fonts': fonts_ok,
            'dropped': len(scenes) - len(kept), 'scenes': [(s['type'], s['in'], s['out'], s['scale']) for s in kept]}
