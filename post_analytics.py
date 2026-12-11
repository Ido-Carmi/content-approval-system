"""Published-post performance history, pulled from Facebook.

entries rows are deleted once a post is published, so this keeps a small separate
record per Facebook post (number, time, length, engagement, reach when the token has
read_insights) for the statistics page. Synced nightly; the first sync backfills.
"""
import logging
import statistics
from collections import defaultdict
from datetime import datetime, timedelta

import pytz
import requests

log = logging.getLogger(__name__)
IL = pytz.timezone('Asia/Jerusalem')

REFRESH_DAYS = 14          # engagement keeps moving for about two weeks, then is frozen
BACKFILL_MAX_POSTS = 1000
VIRAL_THRESHOLD = 1000
LENGTH_BUCKETS = [(0, 300), (300, 700), (700, 1200), (1200, 2000), (2000, 10**9)]
REACH_METRICS = ('post_impressions_unique', 'post_total_media_view_unique')
WEEKDAYS_HE = ['שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת', 'ראשון']
FORMAT_LABELS = {'text': 'טקסט', 'b': 'תמונה B — כרטיס ירוק', 'c': 'תמונה C — מספר גדול', 'd': 'תמונה D — כותרת'}


def ensure_table(db):
    conn = db.get_connection()
    conn.execute('''
        CREATE TABLE IF NOT EXISTS post_history (
            fb_post_id   TEXT PRIMARY KEY,
            post_number  INTEGER,
            published_at TEXT NOT NULL,
            text_length  INTEGER NOT NULL,
            snippet      TEXT,
            reactions    INTEGER DEFAULT 0,
            comments     INTEGER DEFAULT 0,
            shares       INTEGER DEFAULT 0,
            reach        INTEGER,
            updated_at   TEXT
        )''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_post_history_published ON post_history(published_at)')
    # Written by database.mark_published_if_past (same schema) — created here too so stats never fail on it
    conn.execute('''
        CREATE TABLE IF NOT EXISTS post_formats (
            fb_post_id  TEXT PRIMARY KEY,
            post_number INTEGER,
            post_format TEXT,
            summary     TEXT
        )''')
    conn.commit()
    conn.close()


def _parse_message(message: str):
    """'#15718\\ntext' → (15718, 'text')."""
    if message.startswith('#'):
        first, _, rest = message.partition('\n')
        if first[1:].strip().isdigit():
            return int(first[1:].strip()), rest
    return None, message


def _fetch_reach(api_base, token, post_id):
    for metric in REACH_METRICS:
        try:
            r = requests.get(f'{api_base}/{post_id}/insights',
                             params={'metric': metric, 'access_token': token}, timeout=15)
            data = r.json().get('data') or []
            if data and data[0].get('values'):
                return int(data[0]['values'][0].get('value') or 0)
        except Exception:
            continue
    return None


def sync_post_history(db, fb) -> int:
    """Upsert recent posts (all posts on the first run). Returns rows written."""
    ensure_table(db)
    conn = db.get_connection()
    empty = conn.execute('SELECT COUNT(*) FROM post_history').fetchone()[0] == 0
    conn.close()
    cutoff = datetime.now(pytz.utc) - timedelta(days=REFRESH_DAYS)
    limit = BACKFILL_MAX_POSTS if empty else 200

    url = f'{fb.api_base}/{fb.page_id}/posts'
    params = {'access_token': fb.access_token, 'limit': 100,
              'fields': 'id,created_time,message,shares,'
                        'reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0)'}
    rows, done = [], False
    while url and not done and len(rows) < limit:
        resp = requests.get(url, params=params, timeout=30)
        body = resp.json()
        if 'error' in body:
            raise RuntimeError(f"Facebook posts fetch failed: {body['error'].get('message')}")
        for p in body.get('data', []):
            created = datetime.strptime(p['created_time'], '%Y-%m-%dT%H:%M:%S%z')
            if not empty and created < cutoff:
                done = True
                break
            number, text = _parse_message(p.get('message') or '')
            reach = _fetch_reach(fb.api_base, fb.access_token, p['id']) if created >= cutoff else None
            rows.append((p['id'], number, created.astimezone(IL).isoformat(), len(text),
                         text.strip().replace('\n', ' ')[:90],
                         p.get('reactions', {}).get('summary', {}).get('total_count', 0),
                         p.get('comments', {}).get('summary', {}).get('total_count', 0),
                         p.get('shares', {}).get('count', 0), reach,
                         datetime.now(IL).isoformat()))
        url = body.get('paging', {}).get('next')
        params = {}

    conn = db.get_connection()
    conn.executemany('''
        INSERT INTO post_history (fb_post_id, post_number, published_at, text_length, snippet,
                                  reactions, comments, shares, reach, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(fb_post_id) DO UPDATE SET
            reactions=excluded.reactions, comments=excluded.comments, shares=excluded.shares,
            reach=COALESCE(excluded.reach, post_history.reach), updated_at=excluded.updated_at
    ''', rows)
    conn.commit()
    conn.close()
    log.info("post history: %d post(s) synced%s", len(rows), ' (backfill)' if empty else '')
    return len(rows)


def _median(values):
    return statistics.median(values) if values else 0


def compute_stats(db, now=None) -> dict:
    """Everything the statistics page shows. Effects of hour/length/weekday are each
    post's engagement divided by its month's median, so a slow month doesn't make
    whatever hour it happened to use look bad."""
    ensure_table(db)
    now = now or datetime.now(IL)
    conn = db.get_connection()
    rows = [dict(r) for r in conn.execute('''
        SELECT h.*, f.post_format FROM post_history h
        LEFT JOIN post_formats f ON f.fb_post_id = h.fb_post_id
        WHERE h.post_number IS NOT NULL ORDER BY h.published_at''')]
    conn.close()
    if not rows:
        return {'has_data': False}

    for r in rows:
        r['dt'] = datetime.fromisoformat(r['published_at']).astimezone(IL)
        r['month'] = r['dt'].strftime('%Y-%m')
        r['eng'] = r['reactions'] + r['comments'] + r['shares']

    by_month = defaultdict(list)
    for r in rows:
        by_month[r['month']].append(r)
    month_median = {m: _median([x['eng'] for x in v]) for m, v in by_month.items()}
    for r in rows:
        r['ratio'] = r['eng'] / max(1, month_median[r['month']])

    months = []
    for m in sorted(by_month)[-13:]:
        v = by_month[m]
        months.append({'month': m, 'n': len(v), 'median': round(month_median[m]),
                       'viral': sum(x['eng'] >= VIRAL_THRESHOLD for x in v),
                       'reach': round(_median([x['reach'] for x in v if x['reach']])) or None})
    peak = max((x['median'] for x in months), default=1) or 1
    for x in months:
        x['pct'] = round(100 * x['median'] / peak)

    def effect(groups, label_fn, min_n=5):
        out = []
        for key in sorted(groups):
            v = groups[key]
            if len(v) >= min_n:
                out.append({'label': label_fn(key), 'n': len(v),
                            'ratio': round(_median([x['ratio'] for x in v]), 2)})
        top = max((x['ratio'] for x in out), default=1) or 1
        for x in out:
            x['pct'] = round(100 * x['ratio'] / top)
        return out

    hours, lengths, weekdays = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        hours[r['dt'].hour].append(r)
        weekdays[r['dt'].weekday()].append(r)
        for i, (a, b) in enumerate(LENGTH_BUCKETS):
            if a <= r['text_length'] < b:
                lengths[i].append(r)

    def length_label(i):
        a, b = LENGTH_BUCKETS[i]
        return f'{a:,}+ תווים' if b >= 10**9 else f'{a:,}–{b:,} תווים'

    # Image vs text: only compare posts since the first image post, so the text group is
    # the same months as the image groups rather than two years of history.
    first_img = min((r['dt'] for r in rows if r.get('post_format') in FORMAT_LABELS and r['post_format'] != 'text'),
                    default=None)
    formats = defaultdict(list)
    if first_img:
        for r in rows:
            if r['dt'] >= first_img:
                formats[r.get('post_format') or 'text'].append(r)

    last30 = [r for r in rows if r['dt'] >= now - timedelta(days=30)]
    prev30 = [r for r in rows if now - timedelta(days=60) <= r['dt'] < now - timedelta(days=30)]
    m30, p30 = _median([r['eng'] for r in last30]), _median([r['eng'] for r in prev30])
    recent90 = [r for r in rows if r['dt'] >= now - timedelta(days=90)]
    reach30 = [r['reach'] for r in last30 if r['reach']]

    return {
        'has_data': True,
        'tracked': len(rows),
        'since': rows[0]['dt'].strftime('%m/%Y'),
        'median_30': round(m30),
        'change_30': round(100 * (m30 - p30) / p30) if p30 else None,
        'posts_30': len(last30),
        'viral_90': sum(r['eng'] >= VIRAL_THRESHOLD for r in recent90),
        'viral_threshold': VIRAL_THRESHOLD,
        'reach_30': round(_median(reach30)) if reach30 else None,
        'months': months,
        'hours': effect(hours, lambda h: f'{h:02d}:00'),
        'lengths': effect(lengths, length_label),
        'weekdays': effect(weekdays, lambda d: WEEKDAYS_HE[d]),
        'formats': effect({k: v for k, v in formats.items() if k in FORMAT_LABELS},
                          lambda k: FORMAT_LABELS[k], min_n=3),
        'formats_since': first_img.strftime('%d/%m/%Y') if first_img else None,
        'top': [{'number': r['post_number'], 'format': FORMAT_LABELS.get(r.get('post_format') or 'text', ''), 'date': r['dt'].strftime('%d/%m %H:%M'),
                 'eng': r['eng'], 'reactions': r['reactions'], 'comments': r['comments'],
                 'shares': r['shares'], 'length': r['text_length'], 'snippet': r['snippet'],
                 'url': f"https://www.facebook.com/{r['fb_post_id']}"}
                for r in sorted(recent90, key=lambda x: -x['eng'])[:10]],
    }
