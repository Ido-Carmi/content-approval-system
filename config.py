"""
Shared configuration loader for the confessions system.
All modules should import from here instead of defining their own load_config.
"""
import json
import os
import tempfile
import threading
from pathlib import Path

CONFIG_FILE = Path("config.json")

# The one Graph API version for every Facebook/Instagram call. Facebook silently
# upgrades expired versions to its oldest supported one (v24.0 as of Dec 2026).
GRAPH_API_BASE = "https://graph.facebook.com/v24.0"
_config_lock = threading.RLock()


def _read() -> dict:
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}


def _write(config: dict):
    # Temp file + os.replace: a crash mid-write can never leave a truncated config.json.
    fd, tmp = tempfile.mkstemp(dir=str(CONFIG_FILE.resolve().parent), prefix='.config.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if CONFIG_FILE.exists():
            os.chmod(tmp, CONFIG_FILE.stat().st_mode & 0o777)
        os.replace(tmp, CONFIG_FILE)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def load_config() -> dict:
    """Load configuration from config.json"""
    with _config_lock:
        return _read()


def save_config(config: dict):
    """Replace the whole config. Prefer update_config() — saving a dict loaded earlier
    overwrites any key another thread changed in between."""
    with _config_lock:
        _write(config)


def update_config(fn=None, **values) -> dict:
    """Atomically apply changes to the *current* config and save it.
    Pass key=value pairs (None deletes the key) and/or fn(config) that mutates it in place.
    Returns the saved config."""
    with _config_lock:
        config = _read()
        for k, v in values.items():
            if v is None:
                config.pop(k, None)
            else:
                config[k] = v
        if fn:
            fn(config)
        _write(config)
        return config


def comments_filter_ready(config=None) -> bool:
    """Whether the configured comment-filter engine has the credentials it needs.
    'clef' (Cloudflare Workers AI decision model) needs an account id + API token;
    the default 'openai' engine needs an OpenAI API key."""
    if config is None:
        config = load_config()
    engine = config.get('comments_filter_engine', 'openai')
    if engine == 'clef':
        return bool(config.get('cloudflare_account_id') and config.get('cloudflare_api_token'))
    return bool(config.get('openai_api_key'))


def get_auto_comment_texts(config=None) -> set:
    """Return a set of all configured auto-comment texts (used to skip them in comment filtering)."""
    if config is None:
        config = load_config()
    texts = set()
    for i in range(1, 5):
        for t in config.get(f'auto_comment_group_{i}', []):
            if t and t.strip():
                texts.add(t.strip())
        old = config.get(f'auto_comment_text_{i}', '').strip()
        if old:
            texts.add(old)
    return texts
