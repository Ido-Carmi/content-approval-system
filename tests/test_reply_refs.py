from tests.test_app_security import client, _login  # noqa: F401  (pytest fixture)
from database import Database
from post_analytics import ensure_table
from utils import extract_referenced_numbers


def test_detects_cued_and_recent_numbers():
    assert extract_referenced_numbers('ל #15717 היינו בקורס', current_number=15725) == [15717]
    assert extract_referenced_numbers('לכותב וידוי 12000, גם אני', current_number=15725) == [12000]
    # bare number only counts inside the recent window; years/ages don't
    assert extract_referenced_numbers('ב-2026 בגיל 21, כמו 15690', current_number=15725) == [15690]


def test_old_originals_resolve_through_post_history(workdir):
    db = Database(str(workdir / 't.db'))
    assert db.get_fb_post_id_by_number(12000) is None
    ensure_table(db)
    conn = db.get_connection()
    conn.execute("INSERT INTO post_history (fb_post_id, post_number, published_at, text_length, snippet) "
                 "VALUES ('page_old', 12000, '2025-01-01T12:00:00+02:00', 50, 'הוידוי המקורי')")
    conn.commit()
    conn.close()
    assert db.get_fb_post_id_by_number(12000) == 'page_old'
    assert db.get_post_snippet(12000) == 'הוידוי המקורי'


def test_review_page_marks_replies(client):
    import extensions
    _login(client, 'correct horse battery')
    db = extensions.db
    ensure_table(db)
    conn = db.get_connection()
    conn.execute("INSERT INTO post_history (fb_post_id, post_number, published_at, text_length, snippet) "
                 "VALUES ('111_222', 12000, '2025-01-01T12:00:00+02:00', 50, 'המקור')")
    conn.commit()
    conn.close()
    db.add_entry('01/01/2026 10:00:00', 'לכותב וידוי 12000 — גם אני')
    db.add_entry('01/01/2026 10:01:00', 'בלי הפניה בכלל')
    r = client.get('/review', headers={'X-Real-IP': '1.1.1.1'})
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert html.count('תגובה לוידוי') == 1 and '/posts/222' in html and 'המקור' in html
