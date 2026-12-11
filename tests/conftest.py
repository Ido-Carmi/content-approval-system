import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    """Run in an empty temp dir: config.json and content_system.db are relative paths."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'config.json').write_text(json.dumps({
        'skip_shabbat': True,
        'skip_jewish_holidays': True,
        'posting_windows': ['12:00', '18:00'],
    }))
    return tmp_path
