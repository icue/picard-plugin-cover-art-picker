# SPDX-License-Identifier: MIT
"""Standalone network and search helpers; no Picard or Qt dependencies."""
import ipaddress
import json
import re
import socket
import struct
import unicodedata
from urllib.parse import urlencode, urlsplit, urlunsplit, urljoin
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError

MAX_IMAGE = 16 * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024
USER_AGENT = 'Picard-Cover-Art-Picker/0.2 (manual artwork search)'
BROWSER_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
)
APPLE_HOSTS = ('mzstatic.com',)
APPLE_COUNTRIES = ('US', 'CN', 'TW', 'JP')
NETEASE_HOSTS = ('music.126.net', 'music.163.com')
QQ_HOSTS = ('y.gtimg.cn', 'y.qq.com')
DEEZER_HOSTS = ('dzcdn.net',)
BANDCAMP_HOSTS = ('bcbits.com',)

_DEEZER_EMPTY_MD5 = 'd41d8cd98f00b204e9800998ecf8427e'
_QQ_MID_TAIL_RE = re.compile(r'M000([^?]+)')
_QQ_SAFE_TAIL_RE = re.compile(r'^[A-Za-z0-9._-]+$')
_QQ_ORIG_URL_RE = re.compile(r'^(https://y\.gtimg\.cn/music/photo_new/)T002M000([^?]+)$')
_PAREN_DUAL_RE = re.compile(r'^(.+?)\s*[\(（]([^()（）]+)[\)）]\s*$')
_DEEZER_COVER_RE = re.compile(r'^(https://[^/]+/images/cover/[0-9a-f]{32})/(\d+)x\2-000000-\d+-0-0\.jpg$', re.I)
_BANDCAMP_ORIG_RE = re.compile(r'^(https://[^/]+/img/a\d+)_0\.jpg$', re.I)
_APPLE_SIZE_RE = re.compile(r'/\d+x\d+(?:bb)?\.(?:jpg|jpeg|png)$', re.I)


def host_matches(host, allowed):
    return any(host == d or host.endswith('.' + d) for d in allowed)


def checked_url(url, allowed=(), resolve=False):
    """HTTPS only. Reject credentials, local addresses and unusual ports."""
    p = urlsplit(str(url))
    host = (p.hostname or '').lower().rstrip('.')
    if p.scheme.lower() != 'https' or not host or p.username or p.password or p.port not in (None, 443):
        raise ValueError('Only ordinary HTTPS image/API URLs are accepted')
    if allowed and not host_matches(host, allowed):
        raise ValueError('Unexpected host: ' + host)
    if '.' not in host or host.endswith(('.local', '.localhost', '.internal', '.home.arpa')):
        raise ValueError('Local network host rejected')
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        raise ValueError('Non-public address rejected')
    if resolve:
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        if not records or any(not ipaddress.ip_address(r[4][0]).is_global for r in records):
            raise ValueError('Host resolves to a non-public address')
    return urlunsplit(('https', p.netloc, p.path or '/', p.query, ''))


def https_image(url):
    if not isinstance(url, str):
        raise ValueError('Invalid image URL')
    if url.startswith('//'):
        return 'https:' + url
    if url.startswith('http://'):
        return 'https://' + url[7:]
    return url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url, allowed=(), max_bytes=MAX_IMAGE, headers=None):
    # No system proxy, cookies, authentication, or third-party intermediaries.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    headers = {'User-Agent': USER_AGENT, **(headers or {})}
    for _ in range(5):
        url = checked_url(url, allowed, resolve=True)
        try:
            with opener.open(Request(url, headers=headers), timeout=15) as response:
                length = response.headers.get('Content-Length')
                if length and int(length) > max_bytes:
                    raise ValueError('Response exceeds size limit')
                data = response.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise ValueError('Response exceeds size limit')
                return data
        except HTTPError as exc:
            if exc.code not in (301, 302, 303, 307, 308) or not exc.headers.get('Location'):
                exc.close()
                raise
            url = urljoin(url, exc.headers['Location'])
            exc.close()
    raise ValueError('Too many redirects')


def get_json(url, allowed, headers=None):
    return json.loads(fetch(url, allowed, MAX_JSON, headers))


def image_dimensions(data):
    """Parse (width, height) from JPEG, PNG, WebP, GIF, or BMP headers without Qt/Pillow."""
    if not data or len(data) < 16:
        return 0, 0
    if data[:8] == b'\x89PNG\r\n\x1a\n' and len(data) >= 24:
        return struct.unpack('>II', data[16:24])
    if data[:6] in (b'GIF87a', b'GIF89a') and len(data) >= 10:
        return struct.unpack('<HH', data[6:10])
    if data[:2] == b'BM' and len(data) >= 26:
        w, h = struct.unpack('<ii', data[18:26])
        return abs(w), abs(h)
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP' and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b'VP8X':
            return 1 + int.from_bytes(data[24:27], 'little'), 1 + int.from_bytes(data[27:30], 'little')
        if chunk == b'VP8L' and len(data) >= 25:
            b0, b1, b2, b3 = data[21:25]
            return 1 + (((b1 & 0x3F) << 8) | b0), 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
        if chunk == b'VP8 ':
            w, h = struct.unpack('<HH', data[26:30])
            return w & 0x3FFF, h & 0x3FFF
    if data[:2] == b'\xff\xd8':
        i, n = 2, len(data)
        while i + 4 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            while i < n and data[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack('>H', data[i:i + 2])[0]
            if seg_len < 2 or i + seg_len > n:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= n:
                    h, w = struct.unpack('>HH', data[i + 3:i + 7])
                    return w, h
            i += seg_len
    return 0, 0


def candidate_sort_key(width, height, size_bytes=0, order=0):
    """Sort candidates from highest resolution to lowest, breaking ties by squareness, bytes, then order."""
    return (-(width * height), -min(width, height), -size_bytes, order)


def fetch_cover(url, allowed=(), headers=None):
    """Download the highest available resolution for a source cover URL with automatic fallbacks.

    Returns (resolved_url, image_bytes).
    """
    url = str(url)

    # Deezer: 1920x1920 works on >=1920px masters, but silently downgrades to 1200x1200 on 1400/1500px masters.
    m = _DEEZER_COVER_RE.match(url)
    if m:
        base = m.group(1)
        best = None  # ((pixels, min_dim, len), url, data)
        last_err = None
        for variant in (
            f'{base}/1920x1920-000000-100-0-0.jpg',
            f'{base}/1500x1500-000000-100-0-0.jpg',
            f'{base}/1400x1400-000000-100-0-0.jpg',
            f'{base}/1000x1000-000000-80-0-0.jpg',
        ):
            try:
                data = fetch(variant, allowed, headers=headers)
            except Exception as exc:
                last_err = exc
                continue
            w, h = image_dimensions(data)
            rank_key = (w * h, min(w, h), len(data))
            if best is None or rank_key > best[0]:
                best = (rank_key, variant, data)
            if min(w, h) >= 1400:
                break
        if best is not None:
            return best[1], best[2]
        raise last_err

    # QQ Music: prefer unresized master T002M000, descending through CDN presets if unavailable or > MAX_IMAGE.
    m = _QQ_ORIG_URL_RE.match(url)
    if m:
        prefix, tail = m.group(1), m.group(2)
        qq_headers = {'Referer': 'https://y.qq.com/', **(headers or {})}
        variants = [
            f'{prefix}T002M000{tail}',
            f'{prefix}T002R1500x1500M000{tail}',
            f'{prefix}T002R1200x1200M000{tail}',
            f'{prefix}T002R800x800M000{tail}',
            f'{prefix}T002R500x500M000{tail}',
        ]
        last_err = None
        for variant in variants:
            try:
                return variant, fetch(variant, allowed, headers=qq_headers)
            except Exception as exc:
                last_err = exc
        raise last_err

    # Bandcamp: prefer original artist master (_0.jpg), falling back to 1200x1200 (_10.jpg) if > MAX_IMAGE or error.
    m = _BANDCAMP_ORIG_RE.match(url)
    if m:
        fallback = f'{m.group(1)}_10.jpg'
        bc_headers = {'User-Agent': BROWSER_UA, **(headers or {})}
        try:
            return url, fetch(url, allowed, headers=bc_headers)
        except Exception:
            return fallback, fetch(fallback, allowed, headers=bc_headers)

    # Apple Music: if a 3000px request fails or exceeds MAX_IMAGE, fall back to 1200px.
    if allowed == APPLE_HOSTS and '/3000x3000bb.' in url.lower():
        try:
            return url, fetch(url, allowed, headers=headers)
        except Exception:
            fallback = _APPLE_SIZE_RE.sub('/1200x1200bb.jpg', url)
            return fallback, fetch(fallback, allowed, headers=headers)

    return url, fetch(url, allowed, headers=headers)


def norm(s):
    s = unicodedata.normalize('NFKC', str(s or '')).casefold()
    out = []
    for ch in s:
        if 'a' <= ch <= 'z' or '0' <= ch <= '9':
            out.append(ch)
        elif ord(ch) < 0x0300:
            for sub in unicodedata.normalize('NFD', ch):
                if unicodedata.category(sub) != 'Mn' and sub.isalnum():
                    out.append(sub)
        elif ch.isalnum():
            out.append(ch)
    return ''.join(out)


def rank(title, artist, wanted_title, wanted_artist):
    t, a, wt, wa = map(norm, (title, artist, wanted_title, wanted_artist))
    ts = 100 if t and t == wt else 40 if t and wt and (t in wt or wt in t) else 0
    as_ = 30 if a and a == wa else 10 if a and wa and (a in wa or wa in a) else 0
    return ts + as_ + (50 if ts and as_ else 0)


def unique_ranked(rows, limit):
    seen = set()
    result = []
    for _, url, label in sorted(rows, key=lambda row: -row[0]):
        if url in seen:
            continue
        seen.add(url)
        result.append((url, label))
        if len(result) >= limit:
            break
    return result


def _apple_rows(payload, album, artist, size=3000, country=''):
    rows = []
    for item in payload.get('results', []):
        if not isinstance(item, dict) or not item.get('artworkUrl100'):
            continue
        title = str(item.get('collectionName') or '')
        name = str(item.get('artistName') or '')
        url = _APPLE_SIZE_RE.sub(f'/{size}x{size}bb.jpg', item['artworkUrl100'])
        try:
            url = checked_url(url, APPLE_HOSTS)
        except (ValueError, TypeError):
            continue
        label = f'{name} — {title}'
        if item.get('releaseDate'):
            label += ' · ' + str(item['releaseDate'])[:10]
        asset_key = urlsplit(url).path or url
        rows.append((rank(title, name, album, artist), asset_key, url, label, country))
    return rows


def apple_candidates(payload, album, artist, size=3000, limit=8):
    rows = [(score, url, label) for score, _, url, label, _ in _apple_rows(payload, album, artist, size)]
    return unique_ranked(rows, limit)


def netease_candidates(payload, album, artist, limit=8):
    rows = []
    if payload.get('code', 200) != 200:
        raise ValueError('NetEase API returned code ' + str(payload.get('code')))
    for item in (payload.get('result') or {}).get('albums', []):
        if not isinstance(item, dict) or not (item.get('picUrl') or item.get('blurPicUrl')):
            continue
        title = str(item.get('name') or '')
        artists = item.get('artists') or [item.get('artist') or {}]
        name = ' / '.join(str(a.get('name') or '') for a in artists if isinstance(a, dict))
        try:
            url = checked_url(https_image(item.get('picUrl') or item.get('blurPicUrl')), NETEASE_HOSTS)
        except (ValueError, TypeError):
            continue
        rows.append((rank(title, name, album, artist), url, f'{name} — {title}'))
    return unique_ranked(rows, limit)


def _expand_qq_singers(raw_names):
    parts = []
    seen = set()

    def add(value):
        v = str(value or '').strip()
        if v and v not in seen:
            seen.add(v)
            parts.append(v)

    for raw in raw_names:
        s = str(raw or '').strip()
        if not s:
            continue
        add(s)
        m = _PAREN_DUAL_RE.match(s)
        if m:
            add(m.group(1))
            add(m.group(2))
    return parts


def _qq_rows(payload, album, artist):
    if not isinstance(payload, dict):
        return []
    if payload.get('code', 0) != 0:
        raise ValueError('QQ Music API returned code ' + str(payload.get('code')))
    data = payload.get('data') or {}
    rows = []

    # t=8 album search payload
    for item in (data.get('album') or {}).get('list') or []:
        if not isinstance(item, dict):
            continue
        mid = str(item.get('albumMID') or '').strip()
        title = str(item.get('albumName') or '').strip()
        if not mid or not title:
            continue
        raw_pic = str(item.get('albumPic') or '').strip()
        m = _QQ_MID_TAIL_RE.search(raw_pic)
        tail = m.group(1) if m else f'{mid}.jpg'
        if not _QQ_SAFE_TAIL_RE.fullmatch(tail):
            continue
        singer_raw = [item.get('singerName'), item.get('singerTransName')]
        for sg in item.get('singer_list') or []:
            if isinstance(sg, dict):
                singer_raw.extend((sg.get('name'), sg.get('title')))
        singers = _expand_qq_singers(singer_raw)
        display_artist = str(item.get('singerName') or (singers[0] if singers else '')).strip()
        score = max((rank(title, s, album, artist) for s in (singers or [''])), default=0)
        try:
            url = checked_url(f'https://y.gtimg.cn/music/photo_new/T002M000{tail}', QQ_HOSTS)
        except (ValueError, TypeError):
            continue
        label = f'{display_artist} — {title}' if display_artist else title
        rows.append((score, mid, url, label))

    # t=0 song search payload (exposes original foreign artist names and albums omitted by t=8)
    for item in (data.get('song') or {}).get('list') or []:
        if not isinstance(item, dict):
            continue
        alb = item.get('album') or {}
        if not isinstance(alb, dict):
            continue
        mid = str(alb.get('mid') or '').strip()
        title = str(alb.get('name') or alb.get('title') or '').strip()
        if not mid or not title:
            continue
        pmid = str(alb.get('pmid') or '').strip()
        tail = f'{pmid}.jpg' if pmid else f'{mid}.jpg'
        if not _QQ_SAFE_TAIL_RE.fullmatch(tail):
            continue
        singer_raw = []
        primary_names = []
        for sg in item.get('singer') or []:
            if isinstance(sg, dict):
                singer_raw.extend((sg.get('name'), sg.get('title')))
                if sg.get('title') or sg.get('name'):
                    primary_names.append(str(sg.get('title') or sg.get('name')).strip())
        singers = _expand_qq_singers(singer_raw)
        display_artist = ' / '.join(dict.fromkeys(primary_names))
        score = max((rank(title, s, album, artist) for s in (singers or [''])), default=0)
        try:
            url = checked_url(f'https://y.gtimg.cn/music/photo_new/T002M000{tail}', QQ_HOSTS)
        except (ValueError, TypeError):
            continue
        label = f'{display_artist} — {title}' if display_artist else title
        rows.append((score, mid, url, label))

    return rows


def qq_candidates(payload, album, artist, limit=8):
    by_mid = {}
    for score, mid, url, label in _qq_rows(payload, album, artist):
        prev = by_mid.get(mid)
        if prev is None or score > prev[0]:
            by_mid[mid] = (score, url, label)
    return unique_ranked(list(by_mid.values()), limit)


def _deezer_rows(payload, album, artist, artist_fallback=''):
    if not isinstance(payload, dict):
        return []
    err = payload.get('error')
    if isinstance(err, dict):
        raise ValueError(f"Deezer API error {err.get('code')}: {err.get('message', '')}")
    rows = []
    for item in payload.get('data') or []:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get('album'), dict):
            alb = item['album']
            name = str((item.get('artist') or {}).get('name') or artist_fallback)
            rtype = 'album'
        else:
            alb = item
            name = str((item.get('artist') or {}).get('name') or artist_fallback)
            rtype = str(item.get('record_type') or '').lower()
        title = str(alb.get('title') or '').strip()
        md5 = str(alb.get('md5_image') or '').strip().lower()
        if not title or not md5 or md5 == _DEEZER_EMPTY_MD5 or not re.fullmatch(r'[0-9a-f]{32}', md5):
            continue
        url = f'https://cdn-images.dzcdn.net/images/cover/{md5}/1920x1920-000000-100-0-0.jpg'
        try:
            url = checked_url(url, DEEZER_HOSTS)
        except (ValueError, TypeError):
            continue
        score = rank(title, name, album, artist) + (2 if rtype == 'album' else 0)
        label = f'{name} — {title}' if name else title
        rows.append((score, url, label))
    return rows


def deezer_candidates(payload, album, artist, limit=8, artist_fallback=''):
    return unique_ranked(_deezer_rows(payload, album, artist, artist_fallback), limit)


def _bandcamp_rows(payload, album, artist):
    if not isinstance(payload, dict):
        return []
    if payload.get('error'):
        raise ValueError('Bandcamp API error: ' + str(payload.get('error_message') or payload.get('error')))
    rows = []
    for item in payload.get('results') or []:
        if not isinstance(item, dict):
            continue
        rtype = item.get('type')
        art_id = item.get('art_id')
        if rtype not in ('a', 't') or not art_id or not str(art_id).isdigit() or int(art_id) <= 0:
            continue
        title = str((item.get('name') if rtype == 'a' else item.get('album_name')) or '').strip()
        name = str(item.get('band_name') or '').strip()
        if not title:
            continue
        url = f'https://f4.bcbits.com/img/a{int(art_id)}_0.jpg'
        try:
            url = checked_url(url, BANDCAMP_HOSTS)
        except (ValueError, TypeError):
            continue
        score = rank(title, name, album, artist) + (5 if rtype == 'a' else 0)
        label = f'{name} — {title}' if name else title
        rows.append((score, url, label))
    return rows


def bandcamp_candidates(payload, album, artist, limit=6):
    return unique_ranked(_bandcamp_rows(payload, album, artist), limit)


def search_apple(album, artist, countries=APPLE_COUNTRIES, size=3000, limit=8):
    term = ' '.join(x for x in (artist, album) if x)
    if isinstance(countries, str):
        stores = (countries,)
    else:
        stores = tuple(countries) or APPLE_COUNTRIES

    # Deduplicate identical artwork across Apple stores (even across different is*-ssl CDN shards).
    by_asset = {}
    failures = []
    for country in stores:
        query = urlencode({'term': term, 'entity': 'album', 'media': 'music', 'limit': 25, 'country': country})
        try:
            payload = get_json('https://itunes.apple.com/search?' + query, ('itunes.apple.com',))
        except Exception as exc:
            failures.append(f'{country}: {exc}')
            continue
        for score, asset_key, url, label, code in _apple_rows(payload, album, artist, size, country):
            prev = by_asset.get(asset_key)
            if prev is None:
                by_asset[asset_key] = [score, url, label, [code] if code else []]
            else:
                if code and code not in prev[3]:
                    prev[3].append(code)
                if score > prev[0]:
                    prev[0], prev[1], prev[2] = score, url, label

    if not by_asset and failures:
        raise ValueError('Apple Music search failed: ' + '; '.join(failures))

    rows = []
    for score, url, label, codes in by_asset.values():
        full_label = f"{label} [{'/'.join(codes)}]" if codes else label
        rows.append((score, url, full_label))
    matched = [r for r in rows if r[0] > 0]
    return unique_ranked(matched or rows, limit)


def search_netease(album, artist, limit=8):
    term = ' '.join(x for x in (artist, album) if x)
    query = urlencode({'s': term, 'type': 10, 'limit': 25, 'offset': 0, 'total': 'true'})
    headers = {'Referer': 'https://music.163.com/', 'Accept': 'application/json', 'User-Agent': BROWSER_UA}
    payload = get_json('https://music.163.com/api/search/get?' + query, ('music.163.com',), headers)
    # Search responses sometimes omit artwork; try album detail for top candidates.
    albums = (payload.get('result') or {}).get('albums') or []
    missing = [x for x in albums if isinstance(x, dict) and not (x.get('picUrl') or x.get('blurPicUrl')) and str(x.get('id', '')).isdigit()]

    def score(x):
        a = x.get('artist') or {}
        return rank(x.get('name'), a.get('name') if isinstance(a, dict) else '', album, artist)

    failures = []
    for item in sorted(missing, key=score, reverse=True)[:4]:
        try:
            detail = get_json('https://music.163.com/api/album/' + str(item['id']), ('music.163.com',), headers)
            info = detail.get('album') or {}
            item['picUrl'] = info.get('picUrl') or info.get('blurPicUrl')
        except Exception as exc:
            failures.append(str(exc))
    result = netease_candidates(payload, album, artist, limit)
    if not result and failures:
        raise ValueError('NetEase album detail failed: ' + failures[0])
    return result


def search_qq(album, artist, limit=8):
    term = album if norm(artist) == norm(album) else ' '.join(x for x in (artist, album) if x)
    headers = {'Referer': 'https://y.qq.com/', 'Accept': 'application/json', 'User-Agent': BROWSER_UA}

    def query_cp(t_val):
        q = urlencode({
            'w': term, 'p': 1, 'n': 20, 't': t_val,
            'format': 'json', 'inCharset': 'utf-8', 'outCharset': 'utf-8', 'new_json': 1,
        })
        return get_json('https://c.y.qq.com/soso/fcgi-bin/client_search_cp?' + q, ('c.y.qq.com',), headers)

    by_mid = {}

    def merge(rows):
        for score, mid, url, label in rows:
            prev = by_mid.get(mid)
            if prev is None or score > prev[0]:
                by_mid[mid] = (score, url, label)

    rows_t8 = _qq_rows(query_cp(8), album, artist)
    merge(rows_t8)
    best_score = max((r[0] for r in by_mid.values()), default=0)

    # Fall back to song search (t=0) when album search lacks an exact match (helps localized foreign artists).
    if best_score < 180:
        try:
            merge(_qq_rows(query_cp(0), album, artist))
        except Exception:
            if not by_mid:
                raise

    return unique_ranked(list(by_mid.values()), limit)


def search_deezer(album, artist, limit=8):
    term = ' '.join(x for x in (artist, album) if x)
    headers = {'Accept': 'application/json', 'User-Agent': BROWSER_UA}

    def dz_get(path, params):
        return get_json(f'https://api.deezer.com{path}?' + urlencode(params), ('api.deezer.com',), headers)

    rows = []
    rows.extend(_deezer_rows(dz_get('/search/album', {'q': term, 'limit': 25}), album, artist))
    best_score = max((r[0] for r in rows), default=0)

    # Fallback 1: track search catches localized CJK album titles missed by /search/album.
    if best_score < 180:
        try:
            rows.extend(_deezer_rows(dz_get('/search', {'q': term, 'limit': 25}), album, artist))
            best_score = max((r[0] for r in rows), default=0)
        except Exception:
            if not rows:
                raise

    # Fallback 2: artist -> albums recovers cross-script / punctuation mismatches.
    if best_score < 120 and artist:
        try:
            artists_payload = dz_get('/search/artist', {'q': artist, 'limit': 5})
            checked = 0
            for item in artists_payload.get('data') or []:
                if not isinstance(item, dict) or not item.get('id') or not item.get('nb_album'):
                    continue
                if checked >= 2:
                    break
                checked += 1
                aid = str(item['id'])
                if not aid.isdigit():
                    continue
                aname = str(item.get('name') or artist)
                alb_payload = dz_get(f'/artist/{aid}/albums', {'limit': 100})
                rows.extend(_deezer_rows(alb_payload, album, artist, artist_fallback=aname))
            best_score = max((r[0] for r in rows), default=0)
        except Exception:
            if not rows:
                raise

    # Fallback 3: album-only search when artist+album yielded nothing strong.
    if best_score < 120 and album and norm(album) != norm(term):
        try:
            rows.extend(_deezer_rows(dz_get('/search/album', {'q': album, 'limit': 25}), album, artist))
        except Exception:
            if not rows:
                raise

    return unique_ranked(rows, limit)


def search_bandcamp(album, artist, limit=6):
    term = ' '.join(x for x in (artist, album) if x)
    headers = {'Accept': 'application/json', 'User-Agent': BROWSER_UA}

    def bc_get(q):
        url = 'https://bandcamp.com/api/fuzzysearch/2/app_autocomplete?' + urlencode({'q': q})
        return get_json(url, ('bandcamp.com',), headers)

    rows = _bandcamp_rows(bc_get(term), album, artist)
    best_score = max((r[0] for r in rows), default=0)
    if best_score < 120 and album and norm(album) != norm(term):
        try:
            rows.extend(_bandcamp_rows(bc_get(album), album, artist))
        except Exception:
            if not rows:
                raise

    matched = [r for r in rows if r[0] > 0]
    return unique_ranked(matched or rows, limit)
