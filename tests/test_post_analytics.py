from datetime import datetime, timedelta

import pytz

from database import Database
from post_analytics import _parse_message, compute_stats, ensure_table

IL = pytz.timezone('Asia/Jerusalem')


def _insert(db, rows):
    ensure_table(db)
    conn = db.get_connection()
    conn.executemany('''INSERT INTO post_history (fb_post_id, post_number, published_at, text_length,
                        snippet, reactions, comments, shares) VALUES (?,?,?,?,?,?,?,?)''', rows)
    conn.commit()
    conn.close()


def test_parse_message():
    assert _parse_message('#15718\nשלום') == (15718, 'שלום')
    assert _parse_message('no number') == (None, 'no number')


def test_empty_history(workdir):
    assert compute_stats(Database(str(workdir / 't.db'))) == {'has_data': False}


def test_effects_are_relative_to_month(workdir):
    db = Database(str(workdir / 't.db'))
    now = IL.localize(datetime(2026, 12, 11, 20, 0))
    rows, n = [], 0
    # Two months at very different levels; in both, long posts get 2x and 12:00 beats 18:00.
    for month_start, base in ((datetime(2026, 10, 1), 400), (datetime(2026, 11, 1), 50)):
        for day in range(20):
            for hour, length, mult in ((12, 2500, 2), (18, 200, 1)):
                n += 1
                dt = IL.localize(month_start + timedelta(days=day, hours=hour))
                rows.append((f'p{n}', 15000 + n, dt.isoformat(), length, 'x', base * mult, 0, 0))
    _insert(db, rows)
    s = compute_stats(db, now=now)
    assert s['has_data'] and s['tracked'] == 80
    lengths = {x['label']: x['ratio'] for x in s['lengths']}
    assert lengths['2,000+ תווים'] > lengths['0–300 תווים']
    hours = {x['label']: x['ratio'] for x in s['hours']}
    assert hours['12:00'] > hours['18:00']
    assert [m['month'] for m in s['months']] == ['2026-10', '2026-11']
    assert s['viral_90'] == 0
    assert len(s['top']) == 10 and s['top'][0]['eng'] == 800
