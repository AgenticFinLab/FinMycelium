"""Fast-forward the dataset, preserving edits and identical locally generated review files."""
from pathlib import Path

from finmy.dataset import output_directory, within
from finmy.search.summary import directory_lock
from .github_delivery import _blob, _command, _git, check_remote, TRANSPORT


def _generated(name):
    parts = Path(name).parts
    return ((len(parts) >= 3 and parts[0] == 'workbench' and parts[1] in {'review', 'build', 'search', 'collections'})
            or (len(parts) == 6 and parts[0] == 'person-epg' and parts[-2] == 'search'))


def sync_main(root):
    root = Path(root).resolve()
    check_remote(root)
    lock = output_directory(root, 'workbench', 'review-submissions')
    lock.mkdir(parents=True, exist_ok=True)
    with directory_lock(lock):
        if _git(root, 'symbolic-ref', '--short', 'HEAD') != 'main':
            raise ValueError('同步队列需要数据集当前检出 main，请先在 Git 中核对工作分支')
        _git(root, *TRANSPORT, 'fetch', '--no-tags', 'origin', 'refs/heads/main:refs/remotes/origin/main')
        head = _git(root, 'rev-parse', 'HEAD')
        target = _git(root, 'rev-parse', 'refs/remotes/origin/main')
        if head == target:
            return target
        if _command(['git', 'merge-base', '--is-ancestor', head, target], root, check=False).returncode:
            raise ValueError('本机 main 含独立提交，请在 Git 中核对分支')
        names = _command(['git', 'diff', '--name-only', '-z', '--no-renames', head, target], root).stdout
        additions, undo = [], []
        for raw_name in filter(None, names.split(b'\0')):
            name = raw_name.decode()
            if not _generated(name):
                continue
            path = within(root, name)
            if path != root/name or not path.is_file():
                continue
            incoming = _blob(root, target, name)
            if not incoming or _git(root, 'hash-object', '--stdin', data=path.read_bytes()) != incoming:
                continue
            existing = _command(['git', 'ls-files', '--stage', '-z', '--', name], root).stdout
            old = _blob(root, head, name)
            staged = existing.split(b' ', 2)[1].decode() if existing else None
            if staged == incoming or staged != old:
                continue
            # Only adopt ordinary, byte-identical data. All other local edits go through Git's normal checks.
            entry = _command(['git', 'ls-tree', '-z', target, '--', name], root).stdout
            if not entry.startswith(b'100644 blob '):
                continue
            additions.append(b'100644 '+incoming.encode()+b'\t'+raw_name+b'\0')
            undo.append(existing or b'0 '+b'0'*len(incoming)+b'\t'+raw_name+b'\0')
        if additions:
            _git(root, 'update-index', '-z', '--index-info', data=b''.join(additions))
        try:
            _git(root, 'merge', '--ff-only', '--no-overwrite-ignore', '--no-edit', target)
        except (OSError, ValueError) as exc:
            if undo and _git(root, 'rev-parse', 'HEAD') == head:
                _git(root, 'update-index', '-z', '--index-info', data=b''.join(undo))
            raise ValueError('同步未完成，请在 Git 中核对与远端重叠的本地修改') from exc
        return target
