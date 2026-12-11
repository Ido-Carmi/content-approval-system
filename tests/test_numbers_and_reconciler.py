from database import Database
from reconciler import _slot_key, _times_differ


def _approve_new(db, ts, text='x'):
    db.add_entry(ts, text)
    entry_id = db.get_pending_entries()[-1]['id']
    assert db.approve_entry(entry_id, text, 'test', scheduled_time=None)
    conn = db.get_connection()
    n = conn.execute('SELECT post_number FROM entries WHERE id=?', (entry_id,)).fetchone()[0]
    conn.close()
    return n


def test_post_numbers_are_sequential_and_skip_used(workdir):
    db = Database(str(workdir / 'test.db'))
    db.reset_post_number(100)
    assert _approve_new(db, '01/01/2026 10:00:00') == 100
    assert _approve_new(db, '01/01/2026 10:01:00') == 101

    conn = db.get_connection()
    conn.execute("INSERT INTO entries (timestamp, text, status, post_number) VALUES ('t', 'y', 'scheduled', 102)")
    conn.commit()
    conn.close()
    assert _approve_new(db, '01/01/2026 10:02:00') == 103


def test_double_approve_is_rejected(workdir):
    db = Database(str(workdir / 'test.db'))
    db.add_entry('01/01/2026 10:00:00', 'x')
    entry_id = db.get_pending_entries()[0]['id']
    assert db.approve_entry(entry_id, 'x', 'test')
    assert not db.approve_entry(entry_id, 'x', 'test')


def test_times_differ_tolerates_formats():
    assert not _times_differ('2026-12-20T12:00:00+02:00', '2026-12-20T10:00:00+00:00')
    assert not _times_differ('2026-12-20T12:00:00+02:00', '2026-12-20 12:00:00')
    assert _times_differ('2026-12-20T12:00:00+02:00', '2026-12-20T14:00:00+02:00')
    assert _times_differ('2026-12-20T12:00:00+02:00', None)


def test_slot_key_normalises_timezones():
    assert _slot_key('2026-12-20T12:00:00+02:00') == _slot_key('2026-12-20T10:00:00+00:00')
