"""Local process locks shared by Search, Build, and workbench probes."""
from contextlib import contextmanager
import os

if os.name == 'nt':
    import hashlib
    import portalocker
    import win32event
    from portalocker.portalocker import Win32Locker

    # Use LockFileEx for both modes. The default CRT lock has a finite retry limit.
    _windows = Win32Locker()

    def _acquire(stream, shared, blocking):
        flags = portalocker.LOCK_SH if shared else portalocker.LOCK_EX
        try:
            _windows.lock(stream, flags if blocking else flags | portalocker.LOCK_NB)
        except portalocker.AlreadyLocked as exc:
            raise BlockingIOError(str(exc)) from exc
        except portalocker.LockException as exc:
            raise OSError(str(exc)) from exc

    _release = _windows.unlock

    @contextmanager
    def directory_lock(path):
        # Reviews also lock read-only catalogs. Leave no files in the dataset.
        key = os.path.normcase(path.resolve(strict=True))
        name = 'Global\\FinMycelium-' + hashlib.sha256(os.fsencode(key)).hexdigest()
        mutex = win32event.CreateMutex(None, False, name)
        try:
            result = win32event.WaitForSingleObject(mutex, win32event.INFINITE)
            if result not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
                raise OSError('Could not acquire directory mutex')
            try:
                yield
            finally:
                win32event.ReleaseMutex(mutex)
        finally:
            mutex.Close()
else:
    import fcntl

    def _acquire(stream, shared, blocking):
        flags = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(stream, flags if blocking else flags | fcntl.LOCK_NB)

    def _release(stream):
        fcntl.flock(stream, fcntl.LOCK_UN)

    @contextmanager
    def directory_lock(path):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


@contextmanager
def file_lock(path, mode='ab', *, blocking=False, shared=False, busy=None):
    """Keep the lock file stable. Only acquisition conflicts mean 'busy'."""
    with path.open(mode) as stream:
        try:
            _acquire(stream, shared, blocking)
        except BlockingIOError as exc:
            if busy is None:
                raise
            raise ValueError(busy) from exc
        try:
            yield
        finally:
            _release(stream)
