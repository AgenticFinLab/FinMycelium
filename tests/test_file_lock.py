"""Exercise the real OS lock, including contention between Python processes."""
from pathlib import Path
import subprocess
import sys

import pytest

from finmy.file_lock import directory_lock, file_lock


def child(path, code):
    script = """import os, sys
from pathlib import Path
from finmy.file_lock import file_lock
path = Path(sys.argv[1])
"""
    subprocess.run([sys.executable, '-c', script + code, str(path)],
                   cwd=Path(__file__).resolve().parents[1], check=True, timeout=15)


def test_shared_probes_and_exclusive_writer(tmp_path):
    path = tmp_path / '.writer.lock'
    path.touch()
    with file_lock(path, 'rb', shared=True):
        child(path, """
with file_lock(path, 'rb', shared=True):
    pass
try:
    with file_lock(path):
        raise AssertionError('writer bypassed a shared lock')
except BlockingIOError:
    pass
""")
    with file_lock(path):
        child(path, """
for shared in (False, True):
    try:
        with file_lock(path, 'rb', shared=shared):
            raise AssertionError('probe bypassed an exclusive lock')
    except BlockingIOError:
        pass
""")


def test_release_after_worker_exit_and_body_error(tmp_path):
    path = tmp_path / '.writer.lock'
    child(path, """
with file_lock(path):
    os._exit(0)
""")
    with pytest.raises(BlockingIOError, match='inside'):
        with file_lock(path, busy='already running'):
            raise BlockingIOError('inside')
    with file_lock(path):
        assert path.exists()


@pytest.mark.parametrize('directory', [False, True])
def test_waiter_enters_only_after_release(tmp_path, directory):
    folder = tmp_path / '审核'
    folder.mkdir()
    path = folder if directory else folder / '.writer.lock'
    code = """
import sys
from pathlib import Path
from finmy.file_lock import directory_lock, file_lock
path = Path(sys.argv[1])
lock = directory_lock(path) if path.is_dir() else file_lock(path, blocking=True)
print('ready', flush=True)
with lock:
    print('acquired')
"""
    with directory_lock(path) if directory else file_lock(path):
        proc = subprocess.Popen([sys.executable, '-c', code, str(path)],
                                cwd=Path(__file__).resolve().parents[1],
                                stdout=subprocess.PIPE, text=True)
        assert proc.stdout.readline().strip() == 'ready'
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(timeout=0.2)
    try:
        output, _ = proc.communicate(timeout=10)
        assert proc.returncode == 0 and output.strip() == 'acquired'
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if directory:
        assert list(tmp_path.iterdir()) == [folder]
        assert not list(folder.iterdir())
