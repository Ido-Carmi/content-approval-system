import importlib
import sys

import pytest
from werkzeug.security import generate_password_hash


@pytest.fixture
def client(workdir, monkeypatch):
    from config import update_config
    update_config(admin_password_hash=generate_password_hash('correct horse battery'))
    import background_tasks
    monkeypatch.setattr(background_tasks, 'start_scheduler', lambda: None)
    for mod in ('app', 'extensions'):
        sys.modules.pop(mod, None)
    app_module = importlib.import_module('app')
    app_module.app.config['TESTING'] = True
    app_module._login_failures.clear()
    return app_module.app.test_client()


def _login(client, password, ip='1.1.1.1'):
    return client.post('/login', data={'password': password},
                       headers={'X-Real-IP': ip, 'Origin': 'http://localhost'})


def test_cross_origin_post_blocked(client):
    _login(client, 'correct horse battery')
    r = client.post('/deny/1', headers={'Origin': 'https://evil.example', 'X-Real-IP': '1.1.1.1'})
    assert r.status_code == 403


def test_same_origin_post_allowed(client):
    _login(client, 'correct horse battery')
    r = client.post('/deny/999', headers={'Origin': 'http://localhost', 'X-Real-IP': '1.1.1.1'})
    assert r.status_code in (200, 302)


def test_webhook_exempt_from_origin_check(client):
    r = client.post('/webhook', data='{}', headers={'Origin': 'https://facebook.com'},
                    content_type='application/json')
    assert r.status_code != 403 or b'Cross-origin' not in r.data


def test_lockout_is_per_ip(client):
    for _ in range(10):
        _login(client, 'wrong', ip='6.6.6.6')
    r = _login(client, 'correct horse battery', ip='6.6.6.6')
    assert r.status_code == 200          # locked: stays on the login page
    r = _login(client, 'correct horse battery', ip='2.2.2.2')
    assert r.status_code == 302          # a different IP is unaffected


def test_statistics_page_renders_with_and_without_history(client):
    _login(client, 'correct horse battery')
    assert 'עדיין אין נתונים' in client.get('/statistics', headers={'X-Real-IP': '1.1.1.1'}).get_data(as_text=True)

    import extensions
    from post_analytics import ensure_table
    ensure_table(extensions.db)
    conn = extensions.db.get_connection()
    conn.execute("INSERT INTO post_history (fb_post_id, post_number, published_at, text_length, snippet, "
                 "reactions, comments, shares) VALUES ('1_2', 15700, '2026-12-01T12:00:00+02:00', 900, "
                 "'<script>x</script>', 50, 5, 1)")
    conn.commit()
    conn.close()
    html = client.get('/statistics', headers={'X-Real-IP': '1.1.1.1'}).get_data(as_text=True)
    assert 'ביצועי פוסטים' in html and '15700' in html
    assert '<script>x</script>' not in html   # snippets are escaped


def test_destructive_action_needs_typed_confirmation(client):
    _login(client, 'correct horse battery')
    hdr = {'Origin': 'http://localhost', 'X-Real-IP': '1.1.1.1'}
    client.post('/clear_pending', headers=hdr)
    from config import load_config
    assert load_config().get('admin_password_hash')   # sanity: app still configured
    r = client.post('/delete_database', headers=hdr, data={'confirm_text': 'nope'})
    assert r.status_code == 302
    import os
    assert os.path.exists('content_system.db')


def test_approve_keeps_ai_summary_unless_card_holds_one(client):
    import extensions
    _login(client, 'correct horse battery')
    db = extensions.db
    h = {'Origin': 'http://localhost', 'X-Real-IP': '1.1.1.1'}
    for i, (flag, typed) in enumerate((('0', ''), ('1', 'שלי'))):
        db.add_entry(f'01/01/2026 10:0{i}:00', 'x')
        eid = db.get_pending_entries()[-1]['id']
        db.set_summary(eid, 'מה-AI')
        client.post(f'/approve/{eid}', data={'text': 'x', 'summary': typed, 'summary_set': flag}, headers=h)
        expected = 'מה-AI' if flag == '0' else 'שלי'
        assert db.get_entry_card_info(eid)['summary'] == expected


def test_card_preview_renders(client):
    import extensions
    _login(client, 'correct horse battery')
    extensions.db.add_entry('01/01/2026 11:00:00', 'x')
    eid = extensions.db.get_pending_entries()[-1]['id']
    r = client.get(f'/fb-card/{eid}.jpg?style=c', headers={'X-Real-IP': '1.1.1.1'})
    assert r.status_code == 200 and r.mimetype == 'image/jpeg'
