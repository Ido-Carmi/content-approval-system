"""Weekly dependency vulnerability audit: run pip-audit on this app's venv and email
only when something is found (or the audit itself fails — a silently broken check is
worse than a noisy one). Cron: Monday 04:40.

    venv/bin/python audit_deps.py
"""
import html
import json
import os
import subprocess
import sys

import requests

APP_DIR = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(APP_DIR, 'venv', 'bin', 'python')


def run_audit():
    try:
        p = subprocess.run([VENV_PY, '-m', 'pip_audit', '--format', 'json', '--progress-spinner', 'off'],
                           capture_output=True, text=True, timeout=600)
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return [], str(e)
    out = (p.stdout or '').strip()   # exit code 1 just means "vulnerabilities found"
    if not out:
        return [], f'pip-audit produced no output (exit {p.returncode}): {(p.stderr or "")[:400]}'
    try:
        data = json.loads(out)
    except ValueError:
        return [], f'could not parse pip-audit output: {out[:400]}'
    deps = data.get('dependencies', []) if isinstance(data, dict) else data
    return [d for d in deps if d.get('vulns')], None


def main():
    findings, error = run_audit()
    if not findings and not error:
        print('[audit] clean — no email sent')
        return 0

    if error:
        subject = '⚠️ pip-audit לא הצליח לרוץ — confessions'
        body = f'<p>{html.escape(error)}</p>'
    else:
        n = sum(len(d['vulns']) for d in findings)
        subject = f'🔒 confessions: {n} פגיעויות ב-{len(findings)} חבילות'
        rows = ''.join(
            f"<tr><td>{html.escape(d['name'])}</td><td>{html.escape(d['version'])}</td>"
            f"<td>{html.escape(v['id'])}</td><td>{html.escape(', '.join(v.get('fix_versions') or []) or '—')}</td></tr>"
            for d in findings for v in d['vulns'])
        body = ("<table border='1' cellpadding='6' cellspacing='0'><tr><th>חבילה</th><th>גרסה</th>"
                f"<th>מזהה</th><th>תיקון בגרסה</th></tr>{rows}</table>"
                "<p>לעדכון: להעלות את הגרסה המינימלית ב-requirements.txt ולהתקין מחדש.</p>")
    print(f'[audit] {subject}')

    with open(os.path.join(APP_DIR, 'config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    if not cfg.get('resend_api_key') or not cfg.get('notification_emails'):
        print('[audit] no resend key / recipients — cannot email', file=sys.stderr)
        return 1
    r = requests.post('https://api.resend.com/emails',
                      headers={'Authorization': f"Bearer {cfg['resend_api_key']}"},
                      json={'from': cfg.get('resend_from_email'), 'to': cfg['notification_emails'],
                            'subject': subject, 'html': f'<div dir="rtl">{body}</div>'},
                      timeout=30)
    print(f'[audit] email → HTTP {r.status_code}')
    return 0 if r.ok else 1


if __name__ == '__main__':
    sys.exit(main())
