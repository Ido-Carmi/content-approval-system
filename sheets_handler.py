import logging
from datetime import datetime
from typing import Dict, List, Optional

import gspread
from google.oauth2.service_account import Credentials

log = logging.getLogger(__name__)

# Google Forms writes "10/12/2026 00:58:34" (day first). The others are fallbacks.
_TS_FORMATS = ('%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M', '%d/%m/%Y',
               '%Y-%m-%d %H:%M:%S', '%Y-%m-%d')


def parse_timestamp(value) -> Optional[datetime]:
    text = str(value).strip()
    for fmt in _TS_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


class SheetsHandler:
    def __init__(self, sheet_id: str, credentials_file: str = 'credentials.json'):
        self.sheet_id = sheet_id
        self.credentials_file = credentials_file
        self.client = None
        self.sheet = None
        self._authenticate()

    def _authenticate(self):
        try:
            scope = [
                'https://www.googleapis.com/auth/spreadsheets.readonly',
                'https://www.googleapis.com/auth/drive.readonly',
            ]
            creds = Credentials.from_service_account_file(self.credentials_file, scopes=scope)
            self.client = gspread.authorize(creds)
            self.sheet = self.client.open_by_key(self.sheet_id).sheet1
        except Exception as e:
            raise Exception(f"Failed to authenticate with Google Sheets: {str(e)}")

    def fetch_new_entries(self, last_processed_Timestamp: str = None) -> List[Dict]:
        """Rows with a non-empty confession, optionally only those after the given
        day-first timestamp. Column 0 is the form timestamp, column 1 the confession
        (by position — the Hebrew header text has hidden characters)."""
        try:
            records = self.sheet.get_all_records()
            if not records:
                return []
            columns = list(records[0].keys())
            ts_col, text_col = columns[0], columns[1]

            since = parse_timestamp(last_processed_Timestamp) if last_processed_Timestamp else None
            if last_processed_Timestamp and since is None:
                log.warning("sheets: unparseable filter date %r — not filtering", last_processed_Timestamp)

            entries, unparsed = [], 0
            for row in records:
                text = row.get(text_col)
                if text is None or text == '':
                    continue
                ts = str(row.get(ts_col))
                if since is not None:
                    parsed = parse_timestamp(ts)
                    if parsed is None:
                        unparsed += 1
                        continue
                    if parsed <= since:
                        continue
                entries.append({'timestamp': ts, 'text': str(text)})

            if unparsed:
                log.warning("sheets: skipped %d row(s) with unparseable timestamps", unparsed)
            log.info("sheets: %d rows, %d after filter %s", len(records), len(entries),
                     last_processed_Timestamp or '(none)')
            return entries
        except Exception as e:
            raise Exception(f"Failed to fetch new entries: {str(e)}")

    def test_connection(self) -> bool:
        try:
            _ = self.sheet.title
            return True
        except Exception:
            return False
