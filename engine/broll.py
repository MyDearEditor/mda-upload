"""Free B-roll for the Epic style.

One stockpile on the engine's own disk, filled on demand from sources that are free to use in a
commercial video without credit on screen:

  stock    what the stockpile already holds - every clip any earlier video used
  house    our own footage: any video or picture dropped into <stockpile>/house/ (the file name is its tags)
  pixabay  Pixabay's video library (free API key in PIXABAY_API_KEY; Pixabay Content License)
  pexels   Pexels' video library (free API key in PEXELS_API_KEY; Pexels License) - off until a key is set
  aic      public-domain paintings from the Art Institute of Chicago's open-access collection (CC0, no key),
           turned into a slow push-in. Only ever used when the picture has been looked at and approved.

Every clip is cut down once to the same small square file and kept, with where it came from, who made it
and its licence, so the same search never downloads twice and each video can list its sources.
Nothing here ever raises into the edit: a source that fails just returns nothing."""
import hashlib
import json
import logging
import os
import re
import subprocess
import time
import urllib.parse

log = logging.getLogger('mda.broll')
STOCK = os.environ.get('MDA_STOCK_DIR', '/opt/mda/stock')
MAX_MB = int(os.environ.get('MDA_STOCK_MAX_MB', '1500'))
SIDE = 1080                       # every stockpile clip is a SIDE x SIDE square
KEEP_S = 8.0                      # and at most this long
FPS = 30
CACHE_S = 24 * 3600               # Pixabay asks for search results to be cached for a day
UA = 'MyDear.Editor (team video editor; contact mason.fox@legacyfamilylife.com)'
VIDEO_EXT = ('.mp4', '.mov', '.m4v', '.webm')
IMAGE_EXT = ('.jpg', '.jpeg', '.png')
STOP = set('a an the of in on at to for and or with by from into over under up down his her their my your our '
           'is are be man woman person people'.split())
# what we never go looking for: money and luxury pictures read as an income promise
BLOCK = re.compile(r"\b(money|cash|dollars?|bills?|banknotes?|coins?|gold bars?|wealth\w*|rich|million\w*|luxur\w*|"
                   r"lamborghini|ferrari|supercar|sports car|yacht|private jet|mansion|rolex|casino|gambl\w*|"
                   r"lottery|stock market|crypto\w*|bitcoin)\b", re.I)
LICENCE = {'pixabay': 'Pixabay Content License', 'pexels': 'Pexels License',
           'aic': 'CC0 Public Domain Designation', 'house': 'our own footage'}


def _p(*a):
    return os.path.join(STOCK, *a)


def _ready():
    for sub in ('clips', 'thumbs', 'api', 'house', 'tmp'):
        os.makedirs(_p(sub), exist_ok=True)


def _index():
    try:
        return json.load(open(_p('index.json')))
    except Exception:
        return {}


def _save(ix):
    tmp = _p('index.json.tmp')
    json.dump(ix, open(tmp, 'w'), indent=1)
    os.replace(tmp, _p('index.json'))


def _tokens(s):
    return [t for t in re.findall(r'[a-z]{3,}', str(s).lower()) if t not in STOP]


def _curl(url, out=None, headers=(), timeout=45):
    """Fetch with curl (Pixabay turns Python's own client away). The address goes in on stdin, never on
    the command line, and never into an error message: it can carry an API key."""
    cfg = 'url = "%s"\n' % url.replace('\\', '\\\\').replace('"', '\\"')
    cfg += ''.join('header = "%s"\n' % h.replace('"', '\\"') for h in headers)
    cmd = ['curl', '-sS', '-L', '--fail', '--max-time', str(timeout), '-A', UA, '-K', '-']
    cmd += ['-o', out] if out else []
    r = subprocess.run(cmd, input=cfg.encode(), capture_output=True)
    if r.returncode != 0:
        host = urllib.parse.urlparse(url).netloc
        raise RuntimeError('%s: curl exit %d' % (host, r.returncode))
    return r.stdout


def _json(name, url, headers=()):
    """A search, answered from yesterday's copy when there is one."""
    path = _p('api', hashlib.sha1(name.encode()).hexdigest()[:20] + '.json')
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < CACHE_S:
        try:
            return json.load(open(path))
        except Exception:
            pass
    j = json.loads(_curl(url, headers=headers, timeout=25).decode('utf-8', 'replace'))
    json.dump(j, open(path, 'w'))
    return j


def _int(v):
    try:
        return int(float(v))
    except Exception:
        return 0


# ---------------------------------------------------------------- the sources
def _pixabay(q, need):
    key = os.environ.get('PIXABAY_API_KEY', '').strip()
    if not key:
        return []
    url = 'https://pixabay.com/api/videos/?' + urllib.parse.urlencode(
        {'key': key, 'q': q[:100], 'video_type': 'film', 'safesearch': 'true', 'per_page': 12})
    out = []
    for h in _json('pixabay|' + q.lower(), url).get('hits', []):
        if _int(h.get('duration')) < need + 1 or h.get('isAiGenerated') or h.get('isLowQuality') \
                or h.get('isGRated') is False:
            continue
        files = [v for v in (h.get('videos') or {}).values() if v.get('url') and _int(v.get('width'))]
        if not files:
            continue
        files.sort(key=lambda v: min(_int(v['width']), _int(v['height'])))
        big = [v for v in files if min(_int(v['width']), _int(v['height'])) >= SIDE]
        v = big[0] if big else files[-1]
        if min(_int(v['width']), _int(v['height'])) < 700:
            continue
        out.append({'key': 'pixabay-%s' % h['id'], 'src': 'pixabay', 'id': h['id'], 'kind': 'film',
                    'page': h.get('pageURL', ''), 'by': h.get('user', ''), 'tags': h.get('tags', ''),
                    'url': v['url'], 'thumb_url': v.get('thumbnail', ''), 'secs': _int(h.get('duration'))})
    return out


def _pexels(q, need):
    key = os.environ.get('PEXELS_API_KEY', '').strip()
    if not key:
        return []
    url = 'https://api.pexels.com/v1/videos/search?' + urllib.parse.urlencode({'query': q, 'per_page': 12})
    out = []
    for h in _json('pexels|' + q.lower(), url, headers=('Authorization: ' + key,)).get('videos', []):
        if _int(h.get('duration')) < need + 1:
            continue
        files = [v for v in h.get('video_files') or [] if v.get('link') and v.get('file_type') == 'video/mp4'
                 and _int(v.get('width')) and _int(v.get('height'))]
        if not files:
            continue
        files.sort(key=lambda v: min(_int(v['width']), _int(v['height'])))
        big = [v for v in files if min(_int(v['width']), _int(v['height'])) >= SIDE]
        v = big[0] if big else files[-1]
        if min(_int(v['width']), _int(v['height'])) < 700:
            continue
        slug = re.sub(r'[^a-z]+', ' ', urllib.parse.urlparse(h.get('url', '')).path.lower()).replace('video', '').strip()
        out.append({'key': 'pexels-%s' % h['id'], 'src': 'pexels', 'id': h['id'], 'kind': 'film',
                    'page': h.get('url', ''), 'by': (h.get('user') or {}).get('name', ''), 'tags': slug,
                    'url': v['link'], 'thumb_url': h.get('image', ''), 'secs': _int(h.get('duration'))})
    return out


def _aic(q, need):
    """Public-domain paintings. The search is one request; only paintings marked public domain are kept."""
    url = ('https://api.artic.edu/api/v1/artworks/search?' + urllib.parse.urlencode(
        {'q': q, 'query[term][is_public_domain]': 'true', 'limit': 30,
         'fields': 'id,title,image_id,artist_display,date_display,artwork_type_title,is_public_domain'}))
    j = _json('aic|' + q.lower(), url, headers=('AIC-User-Agent: ' + UA,))
    iiif = ((j.get('config') or {}).get('iiif_url') or 'https://www.artic.edu/iiif/2').rstrip('/')
    out = []
    for h in j.get('data', []):
        if not h.get('is_public_domain') or not h.get('image_id') or h.get('artwork_type_title') != 'Painting':
            continue
        who = str(h.get('artist_display') or '').split('\n')[0].strip()
        out.append({'key': 'aic-%s' % h['id'], 'src': 'aic', 'id': h['id'], 'kind': 'art',
                    'page': 'https://www.artic.edu/artworks/%s' % h['id'],
                    'by': '%s. %s, %s. The Art Institute of Chicago.' % (who, h.get('title', ''), h.get('date_display', '')),
                    'tags': '%s painting' % h.get('title', ''),
                    'url': '%s/%s/full/1686,/0/default.jpg' % (iiif, h['image_id']),
                    'thumb_url': '%s/%s/full/400,/0/default.jpg' % (iiif, h['image_id']), 'secs': KEEP_S})
        if len(out) >= 8:
            break
    return out


def _house(ix):
    """Anything dropped into house/ joins the stockpile under its file name."""
    found = []
    try:
        names = sorted(os.listdir(_p('house')))
    except OSError:
        return found
    for n in names:
        stem, ext = os.path.splitext(n)
        if ext.lower() not in VIDEO_EXT + IMAGE_EXT or n.startswith('.'):
            continue
        key = 'house-' + re.sub(r'[^a-z0-9]+', '-', stem.lower()).strip('-')
        if key not in ix:
            found.append({'key': key, 'src': 'house', 'id': n, 'kind': 'film', 'page': '', 'by': '',
                          'tags': re.sub(r'[^A-Za-z]+', ' ', stem).strip(), 'path': _p('house', n), 'secs': KEEP_S})
    return found


SOURCES = {'pixabay': _pixabay, 'pexels': _pexels, 'aic': _aic}


def sources_on():
    """Which outside sources this engine can reach right now (by setup, not by trying them)."""
    on = [s for s, k in (('pixabay', 'PIXABAY_API_KEY'), ('pexels', 'PEXELS_API_KEY')) if os.environ.get(k, '').strip()]
    return on + ['aic']


# ---------------------------------------------------------------- finding
def allowed(q):
    return bool(_tokens(q)) and not BLOCK.search(q)


def _score(q, rec):
    want = set(_tokens(q))
    if not want:
        return 0.0
    if q.lower().strip() in [s.lower() for s in rec.get('said', [])]:
        return 1.0
    have = set(_tokens(rec.get('tags', ''))) | set(t for s in rec.get('said', []) for t in _tokens(s))
    return len(want & have) / float(len(want))


def find(q, kind='film', need=4.0, want=6):
    """Up to `want` candidates for one beat, each with a local 'thumb' picture to judge it by.
    kind 'film' looks at the stockpile, our own folder and the video libraries; kind 'art' at the
    stockpile's paintings and the museum. Least-used first, so the team's videos do not all share one clip."""
    _ready()
    if not allowed(q):
        return []
    ix = _index()
    cands, seen = [], set()

    def add(c):
        if c['key'] not in seen and (c.get('kind') == 'art') == (kind == 'art'):
            seen.add(c['key'])
            cands.append(c)

    local = [(r, _score(q, r)) for r in ix.values() if os.path.exists(_p('clips', r['key'] + '.mp4'))]
    for r, s in sorted([x for x in local if x[1] >= 0.6], key=lambda x: (x[0].get('used', 0), -x[1]))[:3]:
        add(dict(r, have=True))
    for c in _house(ix):
        if _score(q, c) >= 0.5:
            add(c)
    for name in (('aic',) if kind == 'art' else ('pixabay', 'pexels')):
        if len(cands) >= want + 2:
            break
        try:
            for c in SOURCES[name](q, need):
                if c['key'] in ix and os.path.exists(_p('clips', c['key'] + '.mp4')):
                    c = dict(ix[c['key']], have=True)
                add(c)
        except Exception as ex:
            log.warning('b-roll source %s gave nothing for "%s" (%s)', name, q, ex)
    cands.sort(key=lambda c: c.get('used', 0))            # stable: fewest uses first, source order within that
    out = []
    for c in cands:
        if len(out) >= want:
            break
        try:
            c['thumb'] = _thumb(c)
            out.append(c)
        except Exception as ex:
            log.warning('no thumbnail for %s (%s)', c['key'], ex)
    return out


def _thumb(c):
    path = _p('thumbs', c['key'] + '.jpg')
    if os.path.exists(path) and os.path.getsize(path) > 500:
        return path
    if c.get('thumb_url'):
        tmp = _p('tmp', c['key'] + '.thumb.jpg')
        _curl(c['thumb_url'], out=tmp, timeout=20,
              headers=('AIC-User-Agent: ' + UA,) if c['src'] == 'aic' else ())
        src = tmp
    else:
        src = c.get('path') or _p('clips', c['key'] + '.mp4')
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y'] + (['-ss', '1'] if src.lower().endswith(VIDEO_EXT) else [])
                   + ['-i', src, '-frames:v', '1', '-vf',
                      "crop='min(iw,ih)':'min(iw,ih)',scale=320:320", '-q:v', '4', path], check=True)
    if c.get('thumb_url'):
        os.remove(tmp)
    return path


def sheet(cands, path):
    """One strip of numbered thumbnails - what the picker looks at for a beat."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new('RGB', (len(cands) * 330 + 10, 340), (18, 18, 18))
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'epic', 'fonts', 'Inter-Bold.ttf'), 44)
    except Exception:
        f = ImageFont.load_default()
    for i, c in enumerate(cands):
        t = Image.open(c['thumb']).convert('RGB').resize((320, 320))
        im.paste(t, (10 + i * 330, 10))
        d.rectangle((10 + i * 330, 10, 10 + i * 330 + 58, 66), fill=(0, 0, 0))
        d.text((10 + i * 330 + 15, 10), str(i + 1), font=f, fill=(255, 255, 255))
    im.save(path, quality=80)
    return path


# ---------------------------------------------------------------- taking
def take(c, q=''):
    """Make sure the chosen candidate is in the stockpile as a square clip; return its record (with 'file')."""
    _ready()
    ix = _index()
    dst = _p('clips', c['key'] + '.mp4')
    if not (c['key'] in ix and os.path.exists(dst)):
        if c.get('path'):
            raw, mine = c['path'], False
        else:
            raw, mine = _p('tmp', c['key'] + ('.jpg' if c['kind'] == 'art' else '.mp4')), True
            _curl(c['url'], out=raw, timeout=120, headers=('AIC-User-Agent: ' + UA,) if c['src'] == 'aic' else ())
        try:
            _square(raw, dst)
        finally:
            if mine and os.path.exists(raw):
                os.remove(raw)
        ix = _index()
        ix[c['key']] = {k: c.get(k, '') for k in ('key', 'src', 'id', 'kind', 'page', 'by', 'tags')}
        ix[c['key']].update(licence=LICENCE.get(c['src'], ''), added=int(time.time()), used=0, said=[],
                            secs=round(_duration(dst), 2))
    rec = ix[c['key']]
    rec['used'] = rec.get('used', 0) + 1
    rec['last'] = int(time.time())
    if q and q.lower() not in [s.lower() for s in rec.get('said', [])]:
        rec['said'] = (rec.get('said', []) + [q])[-12:]
    _save(ix)
    prune(keep={c['key']})
    return dict(rec, file=dst)


def _duration(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _square(raw, dst):
    """Whatever came in -> SIDE x SIDE, 30 fps, no sound, at most KEEP_S long. A still becomes a slow push-in."""
    tmp = dst + '.part.mp4'
    enc = ['-an', '-r', str(FPS), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', tmp]
    if raw.lower().endswith(IMAGE_EXT):
        n = int(KEEP_S * FPS)
        big = SIDE * 2                                    # zoom on a double-size picture: no pixel shimmer
        vf = (f"scale={big}:{big}:force_original_aspect_ratio=increase,crop={big}:{big},"
              f"zoompan=z='1+0.10*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s={SIDE}x{SIDE}:fps={FPS},setsar=1")
        cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-y', '-i', raw, '-vf', vf, '-frames:v', str(n)] + enc
    else:
        d = _duration(raw)
        off = 1.0 if d >= KEEP_S + 2 else max(0.0, min(0.5, d - 4.5))
        vf = f"fps={FPS},crop='min(iw,ih)':'min(iw,ih)',scale={SIDE}:{SIDE}:flags=lanczos,setsar=1"
        cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-y', '-ss', '%.2f' % off, '-t', str(KEEP_S), '-i', raw, '-vf', vf] + enc
    subprocess.run(cmd, check=True)
    if _duration(tmp) < 1.5:
        os.remove(tmp)
        raise RuntimeError('clip too short after trimming')
    os.replace(tmp, dst)


def prune(keep=()):
    """Stay under the disk allowance: least recently used clips go first."""
    ix = _index()
    sized = []
    for k, r in ix.items():
        f = _p('clips', k + '.mp4')
        if os.path.exists(f):
            sized.append((r.get('last', r.get('added', 0)), k, os.path.getsize(f)))
    total = sum(s for _, _, s in sized)
    changed = False
    for _, k, s in sorted(sized):
        if total <= MAX_MB * 1024 * 1024:
            break
        if k in keep:
            continue
        for f in (_p('clips', k + '.mp4'), _p('thumbs', k + '.jpg')):
            if os.path.exists(f):
                os.remove(f)
        ix.pop(k, None)
        total -= s
        changed = True
    if changed:
        _save(ix)


def credits(recs):
    """One line per clip for the video's sources file."""
    lines = []
    for r in recs:
        lines.append(' | '.join(str(x) for x in (
            r.get('shows', ''), r['src'], r.get('page') or r.get('id', ''), 'by ' + r['by'] if r.get('by') else '',
            r.get('licence', ''), 'used %.2f-%.2fs' % (r['t0'], r['t1']) if 't0' in r else '') if x))
    return lines
