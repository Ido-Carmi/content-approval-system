"""Backups for content_system.db + config.

  python backup.py local    nightly: consistent DB snapshot + config/credentials → backups/ (14 days kept)
  python backup.py offsite  weekly: email a gzipped DB snapshot + config (secrets redacted) via Resend
  python backup.py restore-test  monthly: restore the newest local snapshot to a temp file and check it;
                                 emails only on failure

Restore: gunzip the DB, stop the service, replace content_system.db, start it.
The offsite config has every key/token blanked — re-enter those in Settings after a restore.
"""
import base64
import datetime
import gzip
import json
import os
import shutil
import sqlite3
import sys

import requests

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, 'content_system.db')
CONFIG_PATH = os.path.join(APP_DIR, 'config.json')
CREDS_PATH = os.path.join(APP_DIR, 'credentials.json')
BACKUP_DIR = os.path.join(APP_DIR, 'backups')
KEEP_DAYS = 14
SECRET_MARKERS = ('key', 'token', 'secret', 'password', 'hash')


def snapshot_db(dest: str):
    """sqlite online backup API — safe while the app is writing (a plain cp is not)."""
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()


def redacted_config() -> dict:
    with open(CONFIG_PATH, encoding='utf-8') as f:
        cfg = json.load(f)
    return {k: ('<redacted>' if any(m in k.lower() for m in SECRET_MARKERS) and v else v)
            for k, v in cfg.items()}


def local():
    os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)
    ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    snapshot_db(os.path.join(BACKUP_DIR, f'content_system_{ts}.db'))
    for path, name in ((CONFIG_PATH, 'config'), (CREDS_PATH, 'credentials')):
        if os.path.exists(path):
            dest = os.path.join(BACKUP_DIR, f'{name}_{ts}.json')
            shutil.copyfile(path, dest)  # not copy2: an old source mtime would get it pruned below
            os.chmod(dest, 0o600)
    cutoff = datetime.datetime.now().timestamp() - KEEP_DAYS * 86400
    removed = 0
    for fn in os.listdir(BACKUP_DIR):
        p = os.path.join(BACKUP_DIR, fn)
        if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
            os.remove(p)
            removed += 1
    print(f'[backup] local snapshot {ts} written, {removed} old file(s) removed')


def send_email(subject: str, html: str, attachments=None) -> bool:
    """Send an alert/backup email via Resend to notification_emails. False if not configured/failed."""
    with open(CONFIG_PATH, encoding='utf-8') as f:
        cfg = json.load(f)
    key, to = cfg.get('resend_api_key'), cfg.get('notification_emails')
    if not key or not to:
        print('[email] skipped: no resend_api_key / notification_emails')
        return False
    payload = {'from': cfg.get('resend_from_email'), 'to': to, 'subject': subject,
               'html': f'<div dir="rtl">{html}</div>'}
    if attachments:
        payload['attachments'] = attachments
    r = requests.post('https://api.resend.com/emails', headers={'Authorization': f'Bearer {key}'},
                      json=payload, timeout=60)
    print(f'[email] "{subject}" → HTTP {r.status_code}')
    return r.ok


def _count(path: str, table: str) -> int:
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        return con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    finally:
        con.close()


def restore_test() -> int:
    """Prove the newest local snapshot restores: copy it out, integrity_check, compare row counts."""
    import tempfile
    lines, ok = [], True
    snaps = sorted((f for f in os.listdir(BACKUP_DIR) if f.startswith('content_system_') and f.endswith('.db')),
                   key=lambda f: os.path.getmtime(os.path.join(BACKUP_DIR, f))) if os.path.isdir(BACKUP_DIR) else []
    if not snaps:
        ok, lines = False, ['no local snapshots found in backups/']
    else:
        newest = os.path.join(BACKUP_DIR, snaps[-1])
        age_h = (datetime.datetime.now().timestamp() - os.path.getmtime(newest)) / 3600
        lines.append(f'newest snapshot: {snaps[-1]} ({os.path.getsize(newest) // 1024} KB, {age_h:.0f}h old, {len(snaps)} kept)')
        if age_h > 48:
            ok = False
            lines.append(f'FAIL: newest snapshot is {age_h:.0f}h old — the nightly backup may be broken')
        tmpdir = tempfile.mkdtemp(prefix='restore-test-')
        restored = os.path.join(tmpdir, 'restored.db')
        try:
            shutil.copyfile(newest, restored)
            con = sqlite3.connect(restored)
            try:
                res = con.execute('PRAGMA integrity_check').fetchone()[0]
            finally:
                con.close()
            lines.append(f'integrity_check: {res}')
            if res != 'ok':
                ok = False
                lines.append('FAIL: restored copy is corrupt')
            for table in ('entries', 'post_history', 'ai_examples'):
                try:
                    n_r, n_l = _count(restored, table), _count(DB_PATH, table)
                except sqlite3.Error as e:
                    ok = False
                    lines.append(f'FAIL: {table}: {e}')
                    continue
                lines.append(f'{table}: restored={n_r} live={n_l}')
                if table == 'post_history' and n_l and n_r < n_l * 0.8:
                    ok = False
                    lines.append(f'FAIL: {table} has far fewer rows in the backup than live')
        except Exception as e:
            ok = False
            lines.append(f'FAIL: {e}')
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
    print('[restore-test] ' + ('OK' if ok else 'FAILED'))
    for line in lines:
        print('  ' + line)
    if not ok:
        send_email('⚠️ בדיקת שחזור גיבוי נכשלה — confessions.party',
                   '<p>בדיקת השחזור החודשית של הגיבוי נכשלה:</p><pre dir="ltr">'
                   + '\n'.join(lines).replace('&', '&amp;').replace('<', '&lt;') + '</pre>')
    return 0 if ok else 1


def offsite():
    with open(CONFIG_PATH, encoding='utf-8') as f:
        cfg = json.load(f)
    key, to = cfg.get('resend_api_key'), cfg.get('notification_emails')
    if not key or not to:
        print('[backup] offsite skipped: no resend_api_key / notification_emails')
        return 1
    today = datetime.date.today().isoformat()
    snap = os.path.join(BACKUP_DIR, '.offsite_snap.db')
    os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)
    snapshot_db(snap)
    with open(snap, 'rb') as f:
        db_gz = gzip.compress(f.read())
    os.remove(snap)
    cfg_gz = gzip.compress(json.dumps(redacted_config(), ensure_ascii=False, indent=2).encode())
    payload = {
        'from': cfg.get('resend_from_email'),
        'to': to,
        'subject': f'🗄️ גיבוי שבועי — confessions.party ({today})',
        'html': ('<div dir="rtl"><p>מצורף גיבוי של מסד הנתונים וקובץ ההגדרות '
                 '(מפתחות וטוקנים הוסרו — יש להזין אותם מחדש בהגדרות אחרי שחזור).</p>'
                 '<p>לשחזור: gunzip, לעצור את השירות, להחליף את <code>content_system.db</code>, להפעיל.</p></div>'),
        'attachments': [
            {'filename': f'content_system-{today}.db.gz', 'content': base64.b64encode(db_gz).decode()},
            {'filename': f'config-redacted-{today}.json.gz', 'content': base64.b64encode(cfg_gz).decode()},
        ],
    }
    r = requests.post('https://api.resend.com/emails', headers={'Authorization': f'Bearer {key}'},
                      json=payload, timeout=60)
    print(f'[backup] offsite email {(len(db_gz) + len(cfg_gz)) // 1024} KB → HTTP {r.status_code}')
    return 0 if r.ok else 1


if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    if mode == 'local':
        local()
    elif mode == 'offsite':
        sys.exit(offsite())
    elif mode == 'restore-test':
        sys.exit(restore_test())
    else:
        print(__doc__)
        sys.exit(2)
