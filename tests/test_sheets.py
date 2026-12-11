from sheets_handler import SheetsHandler


class FakeSheet:
    def __init__(self, rows):
        self.rows = rows

    def get_all_records(self):
        return self.rows


def handler(rows):
    h = SheetsHandler.__new__(SheetsHandler)
    h.sheet = FakeSheet(rows)
    return h


ROWS = [
    {'Timestamp': '09/12/2026 23:00:00', ' הוידוי שלך: ': 'old one'},
    {'Timestamp': '10/12/2026 00:58:34', ' הוידוי שלך: ': 'new one'},
    {'Timestamp': '10/12/2026 09:46:38', ' הוידוי שלך: ': ''},
    {'Timestamp': '1/1/2027 7:05:00', ' הוידוי שלך: ': 12345},
    {'Timestamp': 'garbage', ' הוידוי שלך: ': 'bad timestamp'},
]


def test_no_filter_returns_all_non_empty():
    out = handler(ROWS).fetch_new_entries()
    assert [e['text'] for e in out] == ['old one', 'new one', '12345', 'bad timestamp']


def test_filter_is_day_first_and_strictly_after():
    out = handler(ROWS).fetch_new_entries('10/12/2026 00:00:00')
    assert [e['text'] for e in out] == ['new one', '12345']
    assert out[0]['timestamp'] == '10/12/2026 00:58:34'


def test_empty_sheet():
    assert handler([]).fetch_new_entries('10/12/2026 00:00:00') == []
