"""Watchdog for the confessions service — run from cron every 5 minutes.

Checks http://127.0.0.1:5000/health. Two failures in a row → restart the service and
email once; email again when it's healthy after an outage. State lives in a small JSON
file so consecutive runs can count failures. Silent when everything is fine.

  */5 * * * * cd /root/confessions-flask && venv/bin/python healthcheck.py
"""
import json
import os
import subprocess
import time

import requests

from backup import send_email

STATE = '/var/lib/confessions-healthcheck.json'
URL = 'http://127.0.0.1:5000/health'
FAILS_BEFORE_ALERT = 2


def healthy() -> tuple[bool, str]:
    try:
        r = requests.get(URL, timeout=15)
        return r.status_code == 200, f'HTTP {r.status_code}'
    except requests.RequestException as e:
        return False, type(e).__name__


def main():
    try:
        with open(STATE) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    ok, why = healthy()
    fails = 0 if ok else st.get('fails', 0) + 1
    alerted = st.get('alerted', False)

    if ok and alerted:
        down_min = int((time.time() - st.get('since', time.time())) / 60)
        send_email('✅ confessions.party חזר לפעול', f'<p>האתר תקין שוב (היה למטה כ-{down_min} דקות).</p>')
        alerted = False
    elif not ok and fails >= FAILS_BEFORE_ALERT and not alerted:
        subprocess.run(['systemctl', 'restart', 'confessions'], check=False)
        send_email('⚠️ confessions.party לא עונה',
                   f'<p>בדיקת התקינות נכשלה {fails} פעמים ברציפות ({why}). '
                   'השירות הופעל מחדש אוטומטית. תקבל מייל נוסף כשהוא יחזור לפעול.</p>')
        alerted = True
        print(f'[healthcheck] down ({why}), restarted and alerted')

    new = {'fails': fails, 'alerted': alerted,
           'since': st.get('since', time.time()) if (fails or alerted) else None}
    if not ok and fails == 1:
        new['since'] = time.time()
    tmp = STATE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(new, f)
    os.replace(tmp, STATE)


if __name__ == '__main__':
    main()
