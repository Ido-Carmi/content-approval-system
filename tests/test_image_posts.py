import io
from datetime import datetime, timedelta

import pytz
from PIL import Image

import fb_card
import reconciler
from database import Database
from post_analytics import compute_stats, ensure_table

IL = pytz.timezone('Asia/Jerusalem')


# ── format choice ────────────────────────────────────────────────────────────

def test_alternate_is_every_other_post_rotating_styles():
    fmts = [fb_card.choose_format(n, 'alternate') for n in range(100, 112)]
    assert fmts[1::2] == ['text'] * 6                 # odd numbers stay text
    imgs = fmts[0::2]                                 # even numbers rotate through b, c, d
    assert sorted(imgs[:3]) == ['b', 'c', 'd'] and imgs[3:] == imgs[:3]


def test_off_and_all_modes():
    assert {fb_card.choose_format(n, 'off') for n in range(10)} == {'text'}
    assert {fb_card.choose_format(n, 'all') for n in range(10)} == {'b', 'c', 'd'}
    assert fb_card.choose_format(None, 'all') == 'text'
    assert fb_card.choose_format(5, 'nonsense') == 'text'


# ── rendering ────────────────────────────────────────────────────────────────

def test_every_style_renders_a_portrait_jpeg():
    for style in fb_card.STYLES:
        for summary in ('', 'השמירה של 3 בלילה', 'תקציר ארוך מאוד שלא אמור להיכנס בשורה אחת בכלל'):
            img = Image.open(io.BytesIO(fb_card.render(style, 15725, summary)))
            assert img.format == 'JPEG' and img.size == (fb_card.W, fb_card.H)


def test_d_without_summary_falls_back_to_b():
    assert fb_card.render('d', 15725, '') == fb_card.render('b', 15725, '')


# ── approval stores format + keeps the AI summary ───────────────────────────

def _pending(db, ts='01/01/2026 10:00:00', text='x'):
    db.add_entry(ts, text)
    return db.get_pending_entries()[-1]['id']


def _row(db, entry_id):
    conn = db.get_connection()
    r = dict(conn.execute('SELECT * FROM entries WHERE id=?', (entry_id,)).fetchone())
    conn.close()
    return r


def test_approve_sets_format_from_number_and_keeps_ai_summary(workdir):
    db = Database(str(workdir / 't.db'))
    db.reset_post_number(200)
    eid = _pending(db)
    db.set_summary(eid, 'מהבינה', only_if_empty=True)
    assert db.approve_entry(eid, 'x', 'test', image_mode='alternate')
    r = _row(db, eid)
    assert r['post_number'] == 200 and r['post_format'] == fb_card.choose_format(200, 'alternate')
    assert r['summary'] == 'מהבינה'


def test_approve_with_typed_summary_overrides_and_admin_summary_not_overwritten(workdir):
    db = Database(str(workdir / 't.db'))
    eid = _pending(db)
    db.set_summary(eid, 'מהאדמין')
    assert not db.set_summary(eid, 'מהבינה', only_if_empty=True)
    assert db.approve_entry(eid, 'x', 'test', summary='', image_mode='off')
    r = _row(db, eid)
    assert r['summary'] == '' and r['post_format'] == 'text'


def test_missing_summary_query_skips_cleared_ones(workdir):
    db = Database(str(workdir / 't.db'))
    a = _pending(db, '01/01/2026 10:00:00')
    b = _pending(db, '01/01/2026 10:01:00')
    db.set_summary(b, '')
    assert [e['id'] for e in db.get_entries_missing_summary()] == [a]


# ── reconciler ───────────────────────────────────────────────────────────────

class FakeFB:
    def __init__(self):
        self.calls = []

    def schedule_post(self, text, when):
        self.calls.append(('text', text))
        return {'id': f'page_{len(self.calls)}', 'scheduled_time': when.isoformat()}

    def schedule_photo_post(self, image, caption, when):
        self.calls.append(('photo', caption, len(image)))
        return {'id': f'page_{len(self.calls)}', 'scheduled_time': when.isoformat()}

    def update_scheduled_post(self, post_id, new_text=None, new_time=None, image=None):
        self.calls.append(('update', post_id, image is not None, new_text, new_time is not None))
        return {'id': post_id + 'x', 'scheduled_time': (new_time or datetime.now(IL)).isoformat()}


def test_text_post_hash_unchanged_by_image_feature():
    e = {'post_number': 5, 'text': 'hello', 'post_format': 'text', 'summary': 'ignored'}
    assert reconciler.entry_hash(e) == reconciler.text_hash(reconciler.format_post_text(e))
    assert reconciler.entry_hash({**e, 'post_format': None}) == reconciler.entry_hash(e)


def test_image_hash_tracks_summary_and_style():
    e = {'post_number': 5, 'text': 'hello', 'post_format': 'b', 'summary': 'א'}
    assert reconciler.entry_hash(e) != reconciler.entry_hash({**e, 'summary': 'ב'})
    assert reconciler.entry_hash(e) != reconciler.entry_hash({**e, 'post_format': 'c'})


def test_step2_posts_image_entries_as_photos(workdir):
    db = Database(str(workdir / 't.db'))
    fb = FakeFB()
    slot = (datetime.now(IL) + timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0)
    for fmt in ('b', 'text'):
        entry = {'id': _pending(db, f'01/01/2026 10:0{len(fb.calls)}:00'), 'text': 'וידוי',
                 'post_number': 300 + len(fb.calls), 'scheduled_time': slot.isoformat(),
                 'post_format': fmt, 'summary': 'תקציר'}
        reconciler._step_schedule(db, fb, entry, set())
        slot += timedelta(days=1)
    assert [c[0] for c in fb.calls] == ['photo', 'text']
    assert fb.calls[0][1] == '#300\nוידוי'


def test_step3_summary_change_recreates_image_post(workdir):
    db = Database(str(workdir / 't.db'))
    fb = FakeFB()
    slot = (datetime.now(IL) + timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0).isoformat()
    entry = {'id': 1, 'text': 'וידוי', 'post_number': 300, 'scheduled_time': slot, 'post_format': 'c',
             'summary': 'חדש', 'facebook_post_id': 'page_1', 'fb_scheduled_time': slot, 'fb_post_number': 300}
    entry['fb_text_hash'] = reconciler.entry_hash({**entry, 'summary': 'ישן'})
    reconciler._step_sync(db, fb, entry)
    assert fb.calls == [('update', 'page_1', True, '#300\nוידוי', True)]

    fb.calls.clear()
    entry['fb_text_hash'] = reconciler.entry_hash(entry)
    reconciler._step_sync(db, fb, entry)
    assert fb.calls == []            # in sync → nothing to do


# ── published format survives entry cleanup, stats compare formats ──────────

def test_mark_published_records_format(workdir):
    db = Database(str(workdir / 't.db'))
    conn = db.get_connection()
    past = (datetime.now(IL) - timedelta(hours=1)).isoformat()
    conn.execute("""INSERT INTO entries (timestamp, text, status, post_number, facebook_post_id,
                    scheduled_time, fb_scheduled_time, post_format, summary)
                    VALUES ('t', 'x', 'scheduled', 7, 'page_7', ?, ?, 'd', 'כותרת')""", (past, past))
    conn.commit()
    conn.close()
    assert db.mark_published_if_past(datetime.now(IL).isoformat()) == 1
    conn = db.get_connection()
    row = dict(conn.execute('SELECT * FROM post_formats').fetchone())
    conn.close()
    assert row == {'fb_post_id': 'page_7', 'post_number': 7, 'post_format': 'd', 'summary': 'כותרת'}


def test_stats_compare_formats_since_first_image(workdir):
    db = Database(str(workdir / 't.db'))
    ensure_table(db)
    conn = db.get_connection()
    start = IL.localize(datetime(2026, 12, 1, 12))
    # 10 old text posts before images started — must not count in the comparison
    for i in range(10):
        dt = start - timedelta(days=30 + i)
        conn.execute("INSERT INTO post_history (fb_post_id, post_number, published_at, text_length, reactions) "
                     "VALUES (?, ?, ?, 100, 1000)", (f'old{i}', i, dt.isoformat()))
    for i in range(12):
        fid, fmt = f'new{i}', ('text', 'b')[i % 2]
        conn.execute("INSERT INTO post_history (fb_post_id, post_number, published_at, text_length, reactions) "
                     "VALUES (?, ?, ?, 100, ?)", (fid, 100 + i, (start + timedelta(days=i // 2)).isoformat(),
                                                  200 if fmt == 'b' else 100))
        conn.execute("INSERT INTO post_formats VALUES (?, ?, ?, '')", (fid, 100 + i, fmt))
    conn.commit()
    conn.close()
    stats = compute_stats(db, now=IL.localize(datetime(2026, 12, 11, 20)))
    by = {x['label']: x for x in stats['formats']}
    assert by['טקסט']['n'] == 6 and by['תמונה B — כרטיס ירוק']['n'] == 6
    assert by['תמונה B — כרטיס ירוק']['ratio'] > by['טקסט']['ratio']
    assert stats['formats_since'] == '01/12/2026'


# ── summary generation ───────────────────────────────────────────────────────

def test_generate_missing_writes_only_returned_ids(workdir, monkeypatch):
    import post_summary
    db = Database(str(workdir / 't.db'))
    a = _pending(db, '01/01/2026 10:00:00', 'one')
    b = _pending(db, '01/01/2026 10:01:00', 'two')
    monkeypatch.setattr(post_summary, '_ask', lambda client, batch, model=None: {a: 'תקציר א'})
    assert post_summary.generate_missing(db, {'openai_api_key': 'sk-test'}) == 1
    assert _row(db, a)['summary'] == 'תקציר א'
    assert _row(db, b)['summary'] is None          # retried next time
    assert post_summary.generate_missing(db, {}) == 0
