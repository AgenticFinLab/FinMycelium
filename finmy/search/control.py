"""Local search lifecycle shared by command-line and interface clients."""
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
import fcntl
import json
import re
import threading
import uuid

from .state import SearchConfig, SearchState, digest, now, write_json
from .errors import SearchConfigurationError


def task_path(root, task_id):
    if not isinstance(task_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]+',task_id):
        raise ValueError('Invalid task ID')
    return Path(root)/task_id


@contextmanager
def task_lock(root, task_id):
    path=task_path(root,task_id)
    path.mkdir(parents=True,exist_ok=True)
    with (path/'.writer.lock').open('a') as stream:
        try:
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('This task is already running') from exc
        try:
            yield
        finally:
            fcntl.flock(stream,fcntl.LOCK_UN)


class SearchController:
    def __init__(self, root, *, env_file=None, **dependencies):
        self.root=Path(root)
        self.env_file=Path(env_file) if env_file else None
        self.dependencies=dependencies
        self.threads={}
        self.guard=threading.Lock()

    def create(self, task, config, mode='agent'):
        if mode not in {'agent','simple'}:
            raise ValueError('Invalid search mode')
        task_id=uuid.uuid4().hex
        with task_lock(self.root,task_id):
            SearchState(self.root, task_id, task=task, config=config, mode=mode)
        self._sync_records(task_id)
        return task_id

    def inspect(self, task_id):
        path=task_path(self.root,task_id)/'runs/initial'
        data=json.loads((path/'run.json').read_text())
        for name in ('selection','builder_input','complete_material'):
            file=path/(name+'.json')
            data[name]=json.loads(file.read_text()) if file.exists() else None
        return data

    def tasks(self):
        if not self.root.exists(): return []
        return sorted(p.name for p in self.root.iterdir() if (p/'runs/initial/run.json').exists())

    def active(self, task_id):
        thread=self.threads.get(task_id)
        return bool(thread and thread.is_alive())

    def set_build_disposition(self, task_id, disposition):
        """Record a reversible adoption choice without altering retrieval results."""
        if disposition not in {'pending', 'excluded'}:
            raise ValueError('Invalid build disposition')
        with self.guard:
            if self.active(task_id):
                raise ValueError('请先暂停检索，再设置是否参与构建')
            with task_lock(self.root, task_id):
                state = SearchState(self.root, task_id)
                if state.data['status'] == 'running':
                    raise ValueError('请先暂停检索，再设置是否参与构建')
                previous = state.data.get('build_disposition', 'pending')
                if previous != disposition:
                    state.data.setdefault('build_disposition_history', []).append(
                        dict(time=now(), previous=previous, value=disposition))
                    state.data['build_disposition'] = disposition
                    state.save()
        self._sync_records(task_id)

    def pause(self, task_id):
        path=task_path(self.root,task_id)
        if not (path/'runs/initial/run.json').exists(): raise ValueError('Unknown task')
        (path/'pause_requested').touch()

    def configure(self, task_id, values):
        """Explicit revisions retain usage, originals and old configuration."""
        with task_lock(self.root,task_id):
            state=SearchState(self.root,task_id)
            config=SearchConfig(**{**asdict(state.config),**values})
            state.data.setdefault('config_history',[]).append(dict(time=now(),config=state.data['config']))
            trigger = state.data.get('finalization_trigger')
            limit = {'context_limit':'max_model_context_chars', 'model_call_budget':'max_model_calls'}.get(trigger)
            if limit and getattr(config, limit) > getattr(state.config, limit):
                state.data.pop('finalization_trigger', None)
                state.trace(dict(action='finalization_reopened', trigger=trigger,
                                 reason='explicit_budget_increase', parameter=limit))
            state.data['config']=asdict(config)
            state.save()
        self._sync_records(task_id)

    def reassemble(self, task_id, max_chars, *, expand_context=False, expected_parent=None):
        from .handoff import assemble, assemble_sources
        from .budget import BUDGET_POLICY
        with task_lock(self.root,task_id):
            state=SearchState(self.root,task_id)
            previous_revision = state.data.get('handoff_revision')
            if expected_parent is not None:
                from .recovery import verify_parent
                verify_parent(self.root, task_id, self.inspect(task_id), expected_parent)
                if not previous_revision:
                    raise ValueError('尚无可重组的原始交接')
            old = json.loads((state.run_dir/'selection.json').read_bytes())
            complete_path = state.run_dir/'complete_material.json'
            complete = json.loads(complete_path.read_bytes()) if complete_path.exists() else None
            hashes = state.data['handoff_sha256']
            if (digest(old) != hashes['selection'] or
                    (digest(complete) if complete is not None else None) != hashes.get('complete_material')):
                raise ValueError('交接内容与保存版本不一致，无法重新组装')
            if expand_context and (old.get('mode') != 'sources' or complete is None):
                raise ValueError('Reassembling with source context requires a frozen v2 source manifest')
            if old.get('mode') == 'sources' and complete is not None:
                if expand_context:
                    from .handoff_context import revised_manifest
                    complete = revised_manifest(state, complete)
                # A budget change must retain the scoped task's evidence-selection rules.
                policy = (complete.get('retrieval_plan') or {}).get('policy', BUDGET_POLICY)
                payload = assemble_sources(state, old['source_ids'], complete_manifest=complete,
                                           max_chars=max_chars, allocation_policy=policy)
            elif old.get('mode') == 'sources':
                payload = assemble_sources(state,old['source_ids'],versions=old['source_versions'],
                                           gaps=old['gaps'],reason=old['reason'],max_chars=max_chars)
            else:
                payload = assemble(state,old['selected']+[{k:v for k,v in s.items() if k!='omission_reason'} for s in old['omitted']],
                                gaps=old['gaps'],reason=old['reason'],max_chars=max_chars)
            state.data.setdefault('assembly_history', []).append(dict(
                previous_revision=previous_revision, revision=state.data['handoff_revision'],
                max_chars=max_chars, expand_context=expand_context))
            selected = json.loads((state.run_dir/'selection.json').read_text(encoding='utf-8'))
            state.data['status'] = 'finished' if payload['samples'] and selected['reason'] != 'insufficient' else 'insufficient'
            state.save()
            state.trace(dict(action='handoff_reassembled',previous_revision=previous_revision,
                             handoff_revision=state.data.get('handoff_revision'),max_chars=max_chars,
                             budget_policy=selected.get('budget_policy')))
            self._save_summary(task_id)
            return payload

    def start(self, task_id, steps=None, *, foreground=False):
        with self.guard:
            if self.active(task_id): raise ValueError('This task is already running')
            state=self.inspect(task_id)
            if state.get('build_disposition') == 'excluded':
                raise ValueError('该任务已标记不参与构建，请先恢复为待检查')
            if state['status'] in {'finished','insufficient'}:
                raise ValueError('Task ended; review or create a new task')
            if state['task'].get('catalog'):
                from .state import digest
                confirmation = state['task'].get('scope_confirmation', {})
                if confirmation.get('scope_sha256') != digest(state['task'].get('research_scope')):
                    raise ValueError('请确认数据集任务的本次研究范围')
            # Starting/resuming is explicit; no API is triggered by page rendering.
            if not self.dependencies and not state['config']['allow_network']:
                raise ValueError('Enable external calls in task configuration before starting')
            if state.get('mode', 'agent') == 'agent':
                from .semantic_memory import strict_embedding_issue
                issue = strict_embedding_issue(state['config'].get('research_direction', {}), check_device=True,
                                               env_file=self.env_file)
                if issue:
                    raise SearchConfigurationError(issue)
            if not self.dependencies:
                if state.get('mode','agent') == 'agent' and not state['config']['lm_name']:
                    raise ValueError('请先配置独立的搜索侧模型')
                if self.env_file:
                    from finmy.local_environment import load_search_environment
                    load_search_environment(self.env_file)
            if foreground:
                self._worker(task_id, steps, foreground=True)
                return
            (task_path(self.root,task_id)/'pause_requested').unlink(missing_ok=True)
            thread=threading.Thread(target=self._worker,args=(task_id,steps),daemon=True)
            self.threads[task_id]=thread
            thread.start()

    def _worker(self, task_id, steps, *, foreground=False):
        from .pipeline import _run_search
        try:
            with task_lock(self.root,task_id):
                state=SearchState(self.root,task_id)
                if foreground:
                    if state.data['status'] in {'finished', 'insufficient'} or state.data.get('build_disposition') == 'excluded':
                        raise ValueError('任务已结束或退出构建，请检查最新记录')
                    (task_path(self.root,task_id)/'pause_requested').unlink(missing_ok=True)
                try:
                    if state.data.get('mode','agent')=='simple':
                        self._simple(state)
                    else:
                        _run_search(root=self.root,task_id=task_id,max_steps=steps,**self.dependencies)
                except Exception as exc:
                    state=SearchState(self.root,task_id)
                    state.data.update(status='failed',stop_reason=type(exc).__name__)
                    if isinstance(exc, SearchConfigurationError):
                        state.data['stop_reason']='configuration_error'
                        state.data['feedback']={'error':type(exc).__name__, 'hint':str(exc)}
                    state.save()
                state=SearchState(self.root,task_id)
                if state.data['status'] in {'finished','insufficient','limit','failed'}:
                    state.data['completed_at']=now()
                    state.save()
                    self._save_summary(task_id)
                else:
                    self._sync_records(task_id)
        except ValueError:
            # Another process owns this task; do not overwrite its state.
            if foreground:
                raise
            return

    def _save_summary(self, task_id):
        from .summary import publish_summary
        try:
            return publish_summary(self.root, task_id)
        except Exception as exc:
            # Report generation must not turn successful retrieval into a failed search.
            state = SearchState(self.root, task_id)
            state.data['summary'] = {'status':'failed', 'error':str(exc), 'updated_at':now()}
            state.save()
            return state.data['summary']
        finally:
            self._sync_records(task_id)

    def _sync_records(self, task_id):
        from finmy.workbench.records import sync_search
        return sync_search(self.root, task_id)

    def save_summary(self, task_id):
        """Retry publication only: no providers, models or rebuilds."""
        with task_lock(self.root, task_id):
            data = self.inspect(task_id)
            if not data['task'].get('catalog') or data['status'] not in {'finished','insufficient','limit','failed'}:
                raise ValueError('此任务尚无可保存的数据集检索汇总')
            return self._save_summary(task_id)

    def _simple(self, state):
        """Fixed supplied queries and original material; no search-side model."""
        from .tools import SearchTools
        from .handoff import assemble
        from .state import LimitReached
        tools=SearchTools(state,transport=self.dependencies.get('transport'),fetcher=self.dependencies.get('fetcher'))
        task=state.data['task']
        if not state.data.get('seeds_imported'):
            for url in task.get('seed_urls',[]): tools.sources.register(url)
            for path in task.get('local_files',[]): tools.sources.import_file(path)
            state.data['seeds_imported']=True
            state.save()
        queries=task.get('search_queries') or [task['target_name']+' '+' '.join(task.get('key_words',[]))]
        if not isinstance(queries,list) or any(not isinstance(q,str) or not q.strip() for q in queries):
            raise ValueError('Simple search requires nonempty queries')
        state.data['status']='running';state.save()
        for query in queries:
            if (state.root/'pause_requested').exists():
                state.data.update(status='paused',stop_reason='user_pause');state.save();return
            tools.search(query)
        selected=[]
        for sid in list(state.data['sources']):
            if (state.root/'pause_requested').exists():
                state.data.update(status='paused',stop_reason='user_pause');state.save();return
            try:
                result=tools.read_source(sid)
            except LimitReached:
                break
            while result.get('spans'):
                selected.extend(dict(source_id=sid,version=result['version'],block=s['block'],start=s['start'],end=s['end'])
                                for s in result['spans'] if s['end']>s['start'])
                if result['next_location'] is None:break
                if (state.root/'pause_requested').exists():
                    state.data.update(status='paused',stop_reason='user_pause');state.save();return
                result=tools.read_source(sid,result['next_location'])
        payload=assemble(state,selected,gaps=['Simple search has no semantic coverage assessment'],reason='fixed_queries_completed')
        selection = json.loads((state.run_dir/'selection.json').read_text(encoding='utf-8'))
        state.data.update(status='finished' if payload['samples'] and selection['reason'] != 'insufficient'
                          else 'insufficient', stop_reason=selection['reason'])
        state.save()
