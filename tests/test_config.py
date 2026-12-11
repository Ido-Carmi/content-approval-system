import json
import threading

from config import load_config, update_config


def test_update_only_touches_given_keys(workdir):
    update_config(a=1, b=2)
    update_config(b=3)
    cfg = load_config()
    assert cfg['a'] == 1 and cfg['b'] == 3
    assert cfg['skip_shabbat'] is True


def test_none_removes_key(workdir):
    update_config(x='y')
    update_config(x=None)
    assert 'x' not in load_config()


def test_concurrent_updates_are_not_lost(workdir):
    update_config(counter=0)

    def bump():
        for _ in range(50):
            update_config(lambda c: c.__setitem__('counter', c['counter'] + 1))

    threads = [threading.Thread(target=bump) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert load_config()['counter'] == 400


def test_write_is_atomic_no_temp_files_left(workdir):
    update_config(k='v')
    assert [p.name for p in workdir.iterdir() if p.name.startswith('.config.')] == []
    json.loads((workdir / 'config.json').read_text())
