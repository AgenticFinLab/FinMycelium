"""Publish a review batch to the team dataset, with an isolated Git index."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import quote
from threading import Thread

from finmy.dataset import output_directory
from finmy.search.summary import directory_lock
from .review_delivery import batch_id, batch_index, delivery_files, incoming_relative
from .review_package import selection_path
from .review_selection import decision_path

REPOSITORY = 'AgenticFinLab/EPG-dataset'
TRANSPORT = ['-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential']
TARGET = re.compile(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)'
                    r'AgenticFinLab/EPG-dataset(?:\.git)?/?\Z', re.I)


def _command(args, root, *, data=None, env=None, check=True):
    process_env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GH_PROMPT_DISABLED': '1',
                   'GIT_LITERAL_PATHSPECS': '1', **(env or {})}
    try:
        result = subprocess.run(args, cwd=root, input=data or b'', capture_output=True,
                                env=process_env, timeout=120, check=False)
    except FileNotFoundError as exc:
        raise ValueError(f'需要先安装 {args[0]}，见根目录 ENVIRONMENT.md') from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError('GitHub 操作超时，可重试同一批次') from exc
    if check and result.returncode:
        # Remote messages can contain credentials in URLs or arbitrary hooks' output.
        message = result.stderr.lower()
        if any(term in message for term in (b'permission', b'403', b'authentication', b'not logged')):
            raise ValueError('请在设置中核对 GitHub 账号和 EPG-dataset 分支写权限')
        if b'non-fast-forward' in message or b'fetch first' in message:
            raise ValueError('远端分支已有其他修改，请核对该批次')
        raise ValueError(f'{args[0]} 操作未完成，请检查本机连接或登录状态后重试')
    return result


def _git(root, *args, **kwargs):
    return _command(['git', *args], root, **kwargs).stdout.decode().strip()


def check_remote(root):
    if Path(_git(root, 'rev-parse', '--show-toplevel')).resolve() != Path(root).resolve():
        raise ValueError('请在设置中选择 EPG-dataset 的 Git 仓库根目录')
    for flags in ([], ['--push']):
        urls = _git(root, 'remote', 'get-url', *flags, '--all', 'origin').splitlines()
        if len(urls) != 1 or not TARGET.fullmatch(urls[0]):
            raise ValueError('数据集 origin 的读取和推送地址都须指向 AgenticFinLab/EPG-dataset')


def account(root):
    check_remote(root)
    query = ('query { viewer { login databaseId } repository(owner:"AgenticFinLab",'
             'name:"EPG-dataset") { viewerPermission } }')
    result = _command(['gh', 'api', 'graphql', '--hostname', 'github.com', '-f', 'query='+query], root)
    data = json.loads(result.stdout)['data']
    viewer = data['viewer']
    return dict(login=viewer['login'], id=viewer['databaseId'],
                permission=(data.get('repository') or {}).get('viewerPermission', 'NONE'))


class BrowserLogin:
    """Keep only the short-lived device code in the local Streamlit session."""
    def __init__(self, root):
        self.code = None
        try:
            self.process = subprocess.Popen(
                ['gh', 'auth', 'login', '--hostname', 'github.com', '--git-protocol', 'https', '--web'],
                cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, errors='replace')
        except FileNotFoundError as exc:
            raise ValueError('请先安装 GitHub CLI（gh），再连接账号') from exc
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        with self.process.stdout as lines:
            for line in lines:
                match = re.search(r'\b[A-Z0-9]{4}-[A-Z0-9]{4}\b', line)
                if match:
                    self.code = match.group()
        self.process.wait()


def _head(root, branch):
    output = _command(['git', 'rev-parse', '--verify', '--quiet', branch], root, check=False)
    return output.stdout.decode().strip() if output.returncode == 0 else None


def _blob(root, commit, path):
    entry = _git(root, 'ls-tree', '-z', commit, '--', path)
    return entry.split('\t', 1)[0].split(' ')[-1] if entry else None


def _tree_blobs(root, commit, paths):
    objects = {}
    # A folder can contain hundreds of checkpoint files. Keep argument sizes bounded.
    for offset in range(0, len(paths), 128):
        entries = _command(['git', 'ls-tree', '-rz', commit, '--', *paths[offset:offset+128]], root).stdout
        for entry in filter(None, entries.split(b'\0')):
            meta, path = entry.split(b'\t', 1)
            mode, kind, oid = meta.decode().split()
            if mode != '100644' or kind != 'blob':
                raise ValueError('送审路径须为常规文件')
            objects[path.decode()] = oid
    return objects


def _new_commit(root, base, files, items, identity, local_ref):
    with tempfile.TemporaryDirectory() as temporary:
        env = {'GIT_INDEX_FILE': str(Path(temporary)/'index')}
        _git(root, 'read-tree', base, env=env)
        changes = []
        base_tree = _tree_blobs(root, base, list(files))
        local_tree = base_tree if _head(root, 'HEAD') == base else _tree_blobs(root, 'HEAD', list(files))
        for name, raw in sorted(files.items()):
            blob = _git(root, 'hash-object', '-w', '--stdin', data=raw)
            upstream = base_tree.get(name)
            if upstream != blob and upstream != local_tree.get(name):
                raise ValueError('远端材料或送审版本已变化，请先同步数据集再核对')
            changes.append(f'100644 {blob}\t{name}\0'.encode())
        _git(root, 'update-index', '-z', '--index-info', data=b''.join(changes), env=env)
        tree = _git(root, 'write-tree', env=env)
        login = identity['login']
        email = f"{identity['id']}+{login}@users.noreply.github.com"
        author = {'GIT_AUTHOR_NAME': login, 'GIT_AUTHOR_EMAIL': email,
                  'GIT_COMMITTER_NAME': login, 'GIT_COMMITTER_EMAIL': email}
        message = f'feat: submit {len(items)} person events for review\n'
        commit = _git(root, 'commit-tree', tree, '-p', base, data=message.encode(), env=author)
        _git(root, 'update-ref', local_ref, commit, '')
        return commit


def _pr(root, branch):
    args = ['gh', 'pr', 'list', '--repo', REPOSITORY, '--base', 'main', '--head', branch,
            '--state', 'all', '--json', 'url,state,headRefOid,isCrossRepository']
    matches = [pr for pr in json.loads(_command(args, root).stdout) if not pr['isCrossRepository']]
    return next((pr for pr in matches if pr['state'] == 'OPEN'), matches[0] if matches else None)


def publish_batch(root, items):
    root = Path(root).resolve()
    who = account(root)
    if who['permission'] not in {'ADMIN', 'MAINTAIN', 'WRITE'}:
        raise ValueError(f"{who['login']} 需要 EPG-dataset 的送审分支写权限")
    files = delivery_files(root, items)
    batch = batch_id(batch_index(items))
    branch = 'review/batch-' + batch
    local_ref = 'refs/finmy/review-batches/' + batch
    lock = output_directory(root, 'workbench', 'review-submissions')
    lock.mkdir(parents=True, exist_ok=True)
    with directory_lock(lock):
        commit = _head(root, local_ref)
        previous = _pr(root, branch)
        if previous:
            if previous['state'] == 'CLOSED':
                raise ValueError('该批次的 PR 已关闭，请核对原 PR 后再送审')
            if previous['headRefOid'] != commit:
                # A supervisor may have appended a reviewed successor on the original branch.
                head = previous['headRefOid']
                _git(root, *TRANSPORT, 'fetch', '--no-tags', 'origin', head)
                for item in items:
                    folder = incoming_relative(root, item).as_posix()
                    incoming = {name: raw for name, raw in files.items() if name.startswith(folder+'/')}
                    blobs = _tree_blobs(root, head, [folder])
                    if blobs.keys() != incoming.keys() or any(
                            blobs[n] != _git(root, 'hash-object', '--stdin', data=raw) for n, raw in incoming.items()):
                        raise ValueError('原 PR 中的成员交接材料与本批版本不符')
            return dict(url=previous['url'], state=previous['state'], branch=branch)
        _git(root, *TRANSPORT, 'fetch', '--no-tags', 'origin', 'refs/heads/main:refs/remotes/origin/main')
        base = _git(root, 'rev-parse', 'refs/remotes/origin/main')
        for item in items:
            catalog = dict(item['catalog'], root=str(root))
            target = Path(catalog['event_dir'])/'epg/epg.json'
            feedback = decision_path(catalog, item['package_version']).relative_to(root)
            if _blob(root, base, target.as_posix()) or _blob(root, base, feedback.as_posix()):
                raise ValueError('远端已有正式成果或退修结论，请同步后选择新版本')
            pointer = selection_path(catalog).relative_to(root).as_posix()
            upstream = _blob(root, base, pointer)
            if upstream != _blob(root, 'HEAD', pointer) and (item.get('kind') == 'partial' or
                    upstream != _git(root, 'hash-object', '--stdin', data=files[pointer])):
                raise ValueError('远端已更换送审版本，请先同步数据集')
        if not commit:
            commit = _new_commit(root, base, files, items, who, local_ref)
        _git(root, *TRANSPORT, 'push', 'origin', commit+':refs/heads/'+branch)
        title = f'送审 {len(items)} 个人物事件'
        link = f'https://github.com/{REPOSITORY}/blob/{branch}/'
        lines = ['| 事件 | 构建版本 | 交付状态 | 审核材料 |', '| --- | --- | --- | --- |']
        for item in batch_index(items):
            folder = incoming_relative(root, item)
            partial = item['kind'] == 'partial'
            path = folder/('run/state.json' if partial else 'manifest.json')
            label = 'partial · 待收尾' if partial else 'draft · 待内容审核'
            lines.append(f"| {item['catalog']['event_id']} | {item['binding']['build_task_id']} | {label} | "
                         f"[打开材料]({link}{quote(path.as_posix())}) |")
        body = ('主管从本 PR 检出材料审核，在原分支提交逐事件报告和清单。负责人确认版本并合并，主管再办理正式收录。\n\n'
                + '\n'.join(lines) + f'\n\n[批次清单目录](https://github.com/{REPOSITORY}/tree/{branch}/workbench/review/batches)'
                + f' · 主管回交文件 `{batch}.md`')
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as description:
            description.write(body)
            description.flush()
            result = _command(['gh', 'pr', 'create', '--repo', REPOSITORY, '--base', 'main', '--head', branch,
                               '--title', title, '--body-file', description.name], root)
        return dict(url=result.stdout.decode().strip(), state='OPEN', branch=branch)
