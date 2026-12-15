"""Persistent, explicitly started build-only tasks. No search or automatic approval."""
from contextlib import contextmanager
import fcntl
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from finmy.runner.configuration import load_builder_config

from finmy.dataset import dataset_root, output_directory
from finmy.model_config import model_name
from finmy.search.control import task_lock, task_path
from finmy.search.state import write_json
from finmy.workbench.domain import digest, encoded, graph_from_bytes, validate_graph
from finmy.workbench.collection import ordinary_adoptions, prepare_collection, publish_collection, search_snapshot
from finmy.workbench.store import Store, identifier, now

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def worker_lock(root, task_id, *, blocking=True):
    # Starting holds this same lock until the queued row and PID are persisted.
    with (task_path(root, task_id) / ".writer.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError as exc:
            raise ValueError('A build worker is still running; try rendering after it stops') from exc
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def code_version():
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True)
    files = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted((ROOT / "finmy").rglob("*.py"))}
    return {"commit": result.stdout.strip() if result.returncode == 0 else None,
            "python_sources_sha256": digest(files)}


def check_person_code(body):
    if body.get('kind') == 'person_event':
        from finmy.person_epg.build import code_identity
        current = code_version()
        same_code = body['code'] == current
        if body.get('read_recovery') and body['code']['python_sources_sha256'] == current['python_sources_sha256']:
            from finmy.person_epg.event.recovery import validate_recovery
            state = json.loads((Path(body['artifact_directory'])/'state.json').read_text())
            validate_recovery(Path(body['artifact_directory']), state)
            same_code = body['read_recovery'] == state.get('compatible_recovery')
        if not same_code or body['person_code'] != code_identity():
            raise ValueError('构建代码已变化，请从已确认的检索材料创建新任务；旧任务与用量保留')


def build_config(settings, directory):
    Store.validate_configuration(settings)
    kind = settings["builder"]
    filename = "build_only_sparse.yml" if kind == "SparseRagBuilder" else "build_only_agent.yml"
    config = load_builder_config(filename)
    config["lm_name"] = model_name(settings["model"])
    config["save_folder"] = str(Path(directory).resolve() / "output")
    return config


class BuildController:
    def __init__(self, store):
        self.store = store
        self.root = store.root / "builds"
        with store.connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS build_tasks (id TEXT PRIMARY KEY, event_id TEXT NOT NULL, "
                       "body TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL)")

    def tasks(self, event_id=None):
        with self.store.connection() as db:
            query = "SELECT * FROM build_tasks"
            params = ()
            if event_id is not None:
                query += " WHERE event_id=?"
                params = (event_id,)
            rows = db.execute(query + " ORDER BY created DESC,id", params).fetchall()
        return [{**dict(row), "body": json.loads(row["body"])} for row in rows]

    def person_task_headers(self, dataset, person_id):
        """List a person's runs without loading frozen inputs or model transcripts."""
        with self.store.connection() as db:
            return db.execute("""
                SELECT id, created, event_id, status, json_extract(body, '$.disposition') AS disposition,
                       json_extract(body, '$.input_hash') AS input_hash,
                       json_extract(body, '$.artifact_directory') AS artifact_directory,
                       json_extract(body, '$.run_state.output') IS NOT NULL AS has_graph,
                       json_extract(body, '$.catalog.storyline_id') AS storyline_id,
                       json_extract(body, '$.person_config.lm_name') AS model,
                       json_extract(body, '$.provenance.handoff_revision') AS handoff_revision
                FROM build_tasks
                WHERE json_extract(body, '$.catalog.root') = ?
                  AND json_extract(body, '$.catalog.person_id') = ?
                  AND json_extract(body, '$.catalog.kind') = 'person_event'
                ORDER BY created DESC, id DESC
            """, (str(dataset), person_id)).fetchall()

    def inspect(self, task_id):
        task_path(self.root, task_id)
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM build_tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise ValueError("构建任务不存在")
        return {**dict(row), "body": json.loads(row["body"])}

    def save(self, task_id, status, body):
        with self.store.connection() as db:
            db.execute("UPDATE build_tasks SET status=?,body=? WHERE id=?", (status, encoded(body), task_id))

    def create(self, event_id, settings):
        self.store.validate_configuration(settings)
        if self.store.decision(event_id, "scope") != "approved":
            raise ValueError("请先确认研究范围")
        if self.store.decision(event_id, "evidence") != "approved":
            raise ValueError("请先审核当前资料与实际输入")
        bundle = self.store.input_bundle(event_id)
        if not bundle["samples"]:
            raise ValueError("没有可用正文")
        input_hash = digest(bundle)
        task_id = identifier("BUILD-")
        directory = output_directory(dataset_root(self.store.root), 'builds', task_id)
        body = {"artifact_directory": str(directory), "input": bundle, "input_hash": input_hash, "settings": settings,
                "event": self.store.event(event_id), "scope_hash": self.store.target(event_id, "scope"),
                "config": build_config(settings, directory), "code": code_version(),
                "evidence_review": next(r for r in self.store.reviews(event_id)
                    if r["kind"] == "evidence" and r["target"] == input_hash), "attempt": 1}
        adoptions = ordinary_adoptions(self.store, event_id, bundle)
        if adoptions:
            body['catalog'] = adoptions[0]['catalog']
        self._save_prepared(task_id, event_id, body, adoptions)
        return task_id

    def create_person(self, search_controller, search_task_id, config=None, *, confirmed=False, artifact_root=None,
                      expected_revision=None, expected_material=None, confirmation_note=None):
        from finmy.person_epg.input import freeze_search_input
        bundle, provenance = freeze_search_input(search_controller, search_task_id, confirmed=confirmed)
        if expected_revision is not None and expected_revision != provenance['handoff_revision']:
            raise ValueError('交接版本已变化，请重新检查材料')
        if expected_material is not None and expected_material != digest(dict(input=bundle, provenance=provenance)):
            raise ValueError('交接材料或来源已变化，请重新检查材料')
        if confirmation_note is not None:
            if not confirmation_note.strip():
                raise ValueError('请记录本次核对的核心原文和次要缺口')
            provenance['supervisor_confirmation'] = confirmation_note.strip()
        with task_lock(search_controller.root, search_task_id):
            current = search_controller.inspect(search_task_id)
            if current.get('build_disposition') == 'excluded':
                raise ValueError('该任务已标记不参与构建，请先恢复为待检查')
            adopted = search_snapshot(search_controller, search_task_id, current)
        if (adopted['search_input_sha256'] != provenance['search_input_sha256']
                or adopted['handoff_revision'] != provenance['handoff_revision']):
            raise ValueError('检索交接已变化，请重新确认构建输入')
        return self._save_person(bundle, provenance, config, artifact_root, [adopted])

    def create_person_from_collection(self, catalog, config=None, *, expected_manifest, confirmed=False,
                                      supervisor_confirmation=None, supervisor_scope=None):
        """Start from the reviewed catalog input even on a checkout with no search runtime."""
        from finmy.dataset import catalog_event_directory, search_task, target_digest
        from finmy.search.summary import directory_lock
        from .catalog_actions import search_collection
        if not confirmed:
            raise ValueError('请先确认实际构建材料与已知缺口')
        owner = dataset_root(self.store.root)
        if catalog.get('kind') != 'person_event' or not owner or Path(owner).resolve() != Path(catalog['root']).resolve():
            raise ValueError('请选择当前数据集中的人物 event')
        with directory_lock(catalog_event_directory(catalog)):
            collection = search_collection(catalog)
            if not collection or expected_manifest != collection['sha256']:
                raise ValueError('收录的检索材料已变化，请重新查看后确认')
            manifest = collection['manifest']
            if manifest.get('input_file') != 'builder-input.json' or 'builder-input.json' not in collection['files']:
                raise ValueError('此历史收录没有完整构建正文，请打开原检索任务')
            bundle = json.loads(collection['files']['builder-input.json'])
            if digest(bundle) != manifest['input_sha256']:
                raise ValueError('收录正文与确认的输入版本不一致')
            handoffs = manifest.get('search_handoffs', [])
            if len(handoffs) != 1:
                raise ValueError('人物 event 需要一份明确的检索交接记录')
            handoff = handoffs[0]
            # Unbound workbench replay preserves the original package and its scope.
            # Never apply a current proposal to a package missing its confirmation.
            if catalog.get('target_id') or supervisor_confirmation is not None:
                expected = dict(period=catalog['period'], include=catalog['scope_include'], exclude=catalog['scope_exclude'])
                planned = search_task(catalog, **expected)
                original = manifest['catalog']
                if ((original.get('target_id') or 'general') != (catalog.get('target_id') or 'general')
                        or original.get('goal_id') != catalog.get('goal_id')
                        or original.get('target_sha256') != target_digest(planned)
                        or manifest.get('research_scope') != expected
                        or bundle['user_query']['extras']['person_event']['scope'] != expected):
                    raise ValueError('收录的检索范围或个人目标与本次确认不一致')
            provenance = {key: handoff[key] for key in ('search_task_id', 'handoff_revision', 'search_input_sha256')}
            if handoff.get('core_review'):
                provenance['core_review'] = handoff['core_review']
            provenance['catalog'] = {**manifest['catalog'], 'root': str(Path(owner).resolve())}
            if supervisor_confirmation is not None:
                if not supervisor_scope or not supervisor_confirmation.strip():
                    raise ValueError('收录的检索范围与本次确认不一致')
                provenance.update(supervisor_scope=supervisor_scope, supervisor_confirmation=supervisor_confirmation.strip())
            provenance['collected_input'] = dict(directory=str(collection['directory'].relative_to(owner)),
                manifest_sha256=collection['sha256'], receipt_id=manifest.get('collection_id') or manifest['build_task_id'])
            return self._save_person(bundle, provenance, config, None, [])

    def _save_person(self, bundle, provenance, config, artifact_root, adoptions):
        from dataclasses import asdict
        from finmy.person_epg.build import code_identity
        from finmy.person_epg.event.runtime import workbench_event_config
        from finmy.person_epg.event.records import validate_input
        config = workbench_event_config(**(config or {}))
        event = validate_input(bundle)
        if any(event[key] != provenance['catalog'][key] for key in ('event_id', 'person_id', 'storyline_id')):
            raise ValueError('构建正文与目录中的人物、storyline 或 event 不一致')
        task_id = identifier('PBUILD-')
        artifacts = (Path(artifact_root) if artifact_root is not None
                     else output_directory(provenance['catalog']['root'], 'builds'))
        body = {'kind':'person_event', 'graph_schema_version':config.graph_schema_version, 'input':bundle, 'input_hash':digest(bundle),
                'event':{'event_id':event['event_id'], 'event_name_en':event['event_name'] + ' — ' + event['person_name']},
                'catalog':provenance['catalog'], 'provenance':provenance, 'scope_hash':digest(event['scope']),
                'input_confirmation':{'time':now(), 'basis':'User confirmed the actual material and known gaps'},
                'person_config':asdict(config), 'code':code_version(), 'person_code':code_identity(),
                'config':{'builder_type':'PersonEvent', 'lm_name':config.lm_name},
                'artifact_directory':str((artifacts/task_id).resolve()), 'resume':False}
        self._save_prepared(task_id, event['event_id'], body, adoptions)
        return task_id

    def _save_prepared(self, task_id, event_id, body, adoptions):
        created = now()
        collection = prepare_collection(task_id, body, adoptions, created_at=created)
        if collection:
            body['search_collection'] = collection
        def previous_manifest(previous_id):
            with self.store.connection() as db:
                row = db.execute('SELECT body FROM build_tasks WHERE id=?', (previous_id,)).fetchone()
            return json.loads(row['body']).get('search_collection', {}).get('manifest_sha256') if row else None
        with publish_collection(body.get('catalog'), collection, manifest_lookup=previous_manifest):
            with self.store.connection() as db:
                db.execute('INSERT INTO build_tasks VALUES(?,?,?,?,?)',
                           (task_id,event_id,encoded(body),'ready',created))

    def prepare_person_read_recovery(self, task_id):
        """Explicit offline repair migration; never queue/start a worker."""
        from finmy.person_epg.event.recovery import compatible_workbench, prepare_record_recovery
        from finmy.person_epg.build import code_identity
        from finmy.search.summary import directory_lock
        with task_lock(self.root, task_id):
            row = self.inspect(task_id); body = row['body']
            if body.get('kind') != 'person_event' or row['status'] != 'failed':
                raise ValueError('Choose the failed native person Event task')
            if body.get('read_recovery'):
                check_person_code(body)
                return dict(task_id=task_id, recovery=body['read_recovery'], ready_to_resume=True, model_started=False)
            if not compatible_workbench(body['code']):
                raise ValueError('Workbench changes exceed the supported read repair')
            directory = Path(body['artifact_directory'])
            with directory_lock(directory):
                from finmy.person_epg.event.records import json_bytes
                state = json.loads((directory/'state.json').read_text())
                if (hashlib.sha256(json_bytes(body['input'])).hexdigest() != state.get('original_input_sha256', state['input_sha256'])
                        or body['person_config'] != state['config']):
                    raise ValueError('Recovery retains the exact saved input and all current budgets')
                recovery = prepare_record_recovery(directory)
                body.setdefault('code_history', []).append(dict(code=body['code'], person_code=body['person_code'], recovery=recovery))
                body.update(code=code_version(), person_code=code_identity(), read_recovery=recovery, resume=True)
                self.save(task_id, 'failed', body)
            return dict(task_id=task_id, recovery=recovery, ready_to_resume=True, model_started=False)

    def prepare_person_relation_recovery(self, task_id, *, max_context_chars, max_read_calls, max_read_chars):
        """Prepare an audited relation repair; the owner starts the worker separately."""
        from finmy.person_epg.event.recovery import (RELATION_RECORD, compatible_relation_workbench,
                                                   prepare_relation_recovery, validate_recovery)
        from finmy.person_epg.event.records import json_bytes
        from finmy.person_epg.build import code_identity
        from finmy.search.summary import directory_lock
        with task_lock(self.root, task_id):
            row = self.inspect(task_id); body = row['body']
            if body.get('kind') != 'person_event' or row['status'] not in {'limit', 'ready'}:
                raise ValueError('Choose the stopped native person Event task')
            if body.get('read_recovery', {}).get('record') == RELATION_RECORD:
                check_person_code(body)
            elif not compatible_relation_workbench(body['code']):
                raise ValueError('Workbench changes exceed the supported relation repair')
            directory = Path(body['artifact_directory'])
            with directory_lock(directory):
                state = json.loads((directory/'state.json').read_text())
                previous = state['config']
                if state.get('compatible_recovery', {}).get('record') == RELATION_RECORD:
                    recorded = validate_recovery(directory, state)
                    previous = recorded['previous_config']
                if (hashlib.sha256(json_bytes(body['input'])).hexdigest() != state.get('original_input_sha256', state['input_sha256'])
                        or body['person_config'] not in (previous, state['config'])):
                    raise ValueError('Recovery requires the exact saved input and recorded configuration')
                recovery = prepare_relation_recovery(directory, max_context_chars=max_context_chars,
                    max_read_calls=max_read_calls, max_read_chars=max_read_chars)
                state = json.loads((directory/'state.json').read_text())
                if body.get('read_recovery') != recovery:
                    body.setdefault('code_history', []).append(dict(code=body['code'], person_code=body['person_code'],
                        person_config=body['person_config'], recovery=recovery))
                body.update(code=code_version(), person_code=code_identity(), person_config=state['config'],
                    read_recovery=recovery, resume=True, run_state=state)
                self.save(task_id, row['status'], body)
            return dict(task_id=task_id, recovery=recovery, ready_to_resume=True, model_started=False)

    def prepare_person_output_recovery(self, task_id, *, max_new_tokens):
        """Raise a confirmed output ceiling without starting or resetting the task."""
        from finmy.person_epg.event.recovery import (OUTPUT_RECORD, compatible_output_workbench,
                                                   prepare_output_recovery, validate_recovery)
        from finmy.person_epg.event.records import json_bytes
        from finmy.person_epg.build import code_identity
        from finmy.search.summary import directory_lock
        with task_lock(self.root, task_id):
            row = self.inspect(task_id); body = row['body']
            if body.get('kind') != 'person_event' or row['status'] not in {'failed', 'ready'}:
                raise ValueError('Choose the native person Event task stopped by output truncation')
            if body.get('read_recovery', {}).get('record') == OUTPUT_RECORD:
                check_person_code(body)
            elif not compatible_output_workbench(body['code']):
                raise ValueError('Workbench changes exceed the supported output recovery')
            directory = Path(body['artifact_directory'])
            with directory_lock(directory):
                state = json.loads((directory/'state.json').read_text())
                previous = state['config']
                if state.get('compatible_recovery', {}).get('record') == OUTPUT_RECORD:
                    previous = validate_recovery(directory, state)['previous_config']
                if (hashlib.sha256(json_bytes(body['input'])).hexdigest() != state.get('original_input_sha256', state['input_sha256'])
                        or body['person_config'] not in (previous, state['config'])):
                    raise ValueError('Recovery requires the exact saved input and recorded configuration')
                recovery = prepare_output_recovery(directory, max_new_tokens=max_new_tokens)
                state = json.loads((directory/'state.json').read_text())
                if body.get('read_recovery') != recovery:
                    body.setdefault('code_history', []).append(dict(code=body['code'], person_code=body['person_code'],
                        person_config=body['person_config'], recovery=recovery))
                body.update(code=code_version(), person_code=code_identity(), person_config=state['config'],
                    read_recovery=recovery, resume=True, run_state=state)
                self.save(task_id, row['status'], body)
            return dict(task_id=task_id, recovery=recovery, ready_to_resume=True, model_started=False)

    def prepare_person_resume(self, task_id, *, max_calls=None):
        from finmy.person_epg.event.runtime import EventBuildConfig
        with task_lock(self.root,task_id):
            row=self.inspect(task_id);body=row['body']
            if body.get('kind')!='person_event' or row['status'] not in {'failed','interrupted','partial','limit','paused'}:
                raise ValueError('只有未完成的人物构建任务可准备恢复')
            if body.get('disposition') == 'discarded':
                raise ValueError('请先恢复已舍弃草稿')
            state_path = Path(body['artifact_directory']) / 'state.json'
            if state_path.is_file() and json.loads(state_path.read_text()).get('offline_revisions'):
                raise ValueError('已有人工收尾修订；继续模型构建请从相同确认输入新建任务，保留当前修订')
            check_person_code(body)
            config=dict(body['person_config'])
            if body.get('graph_schema_version') != 'person-event-1.0':
                raise ValueError('旧协议任务可查看或重绘；请用确认过的原始输入建立新构建任务')
            if max_calls is not None:
                if max_calls < config['max_calls']:
                    raise ValueError('恢复不得降低累计调用上限')
                config['max_calls']=max_calls
            EventBuildConfig.from_saved(config)
            (Path(body['artifact_directory'])/'pause_requested').unlink(missing_ok=True)
            body.update(person_config=config,resume=(Path(body['artifact_directory'])/'state.json').is_file())
            self.save(task_id,'ready',body)

    def pause_person(self, task_id):
        from finmy.person_epg.event.runtime import write_json as write_control
        row = self.inspect(task_id)
        if row['body'].get('kind') != 'person_event' or row['status'] not in {'queued', 'running'}:
            raise ValueError('只有运行中的人物构建任务可请求暂停')
        check_person_code(row['body'])
        # The worker owns the execution lock. A separate request file lets the
        # current response finish; it does not overwrite live task state.
        write_control(Path(row['body']['artifact_directory'])/'pause_requested',
                   {'task_id': task_id, 'requested_at': now()})

    def current(self, row):
        eid, body = row["event_id"], row["body"]
        if body.get('kind') == 'person_event':
            from finmy.person_epg.input import validate_input
            try:
                event = validate_input(body['input'])
                return digest(body['input']) == body['input_hash'] and digest(event['scope']) == body['scope_hash']
            except (ValueError, KeyError, TypeError):
                return False
        return (digest(self.store.input_bundle(eid)) == body["input_hash"]
                and self.store.target(eid, "scope") == body["scope_hash"]
                and self.store.decision(eid, "scope") == "approved"
                and self.store.decision(eid, "evidence") == "approved")

    def start(self, task_id, *, allow_network=False):
        if not allow_network:
            raise ValueError("请明确允许本次构建调用模型接口")
        with task_lock(self.root, task_id):
            row = self.inspect(task_id)
            if row["status"] != "ready":
                raise ValueError("仅可启动待启动任务；失败后请创建新的构建任务")
            if not self.current(row):
                raise ValueError("输入或审核状态已变化，请重新确认并创建构建任务")
            body = row["body"]
            check_person_code(body)
            body.update(start_requested=now(), queued_at=time.time())
            self.save(task_id, "queued", body)
            try:
                # Separate worker survives page changes and Streamlit restarts.
                directory = Path(body.get('artifact_directory') or task_path(self.root, task_id))
                directory.mkdir(parents=True, exist_ok=True)
                with (directory / "worker.log").open("ab") as log:
                    from finmy.local_environment import build_environment
                    worker = subprocess.Popen([sys.executable, "-m", "finmy.workbench.build_tasks",
                        "--root", str(self.store.root), "--task", task_id], cwd=ROOT,
                        stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                        env=build_environment(ROOT/'.env'))
                body["pid"] = worker.pid
                self.save(task_id, "queued", body)
            except Exception as exc:
                body["error_type"] = type(exc).__name__
                self.save(task_id, "failed", body)
                raise ValueError("构建进程未能启动") from exc

    def set_disposition(self, task_id, value, *, reason=''):
        from .graph_collection import build_collection
        if value not in {'pending', 'discarded'}:
            raise ValueError('无效草稿处理选择')
        with worker_lock(self.root, task_id, blocking=False):
            row = self.inspect(task_id); body = row['body']
            if row['status'] in {'ready', 'queued', 'running'}:
                raise ValueError('请等待构建停止后处理草稿')
            accepted_ordinary = (body.get('kind') != 'person_event' and body.get('graph_id')
                and self.store.decision(row['event_id'], 'graph') == 'approved'
                and self.store.graphs(row['event_id'])[0]['id'] == body['graph_id'])
            if value == 'discarded' and (build_collection(row) or accepted_ordinary):
                raise ValueError('请先撤回已收录成果，再舍弃草稿')
            if value == 'discarded' and not reason.strip():
                raise ValueError('请填写舍弃原因')
            body['disposition'] = value
            body.setdefault('disposition_history', []).append(dict(value=value, reason=reason.strip(), time=now()))
            if value == 'discarded' and body.get('kind') == 'person_event' and body.get('catalog'):
                from .graph_collection import registry
                from .review_selection import retire_selection, selected_review
                from finmy.search.summary import directory_lock
                catalog = body['catalog']
                if selected_review(catalog):
                    with directory_lock(registry(catalog)[0].parent), retire_selection(catalog, task_id):
                        self.save(task_id, row['status'], body)
                    return
            self.save(task_id, row['status'], body)

    def cancel(self, task_id):
        with task_lock(self.root, task_id):
            row = self.inspect(task_id)
            if row["status"] != "ready":
                raise ValueError("只能取消尚未启动的构建任务")
            self.save(task_id, "cancelled", row["body"])

    def reconcile(self, task_id):
        """Interrupted workers are never silently rerun or charged again."""
        row = self.inspect(task_id)
        if row["status"] not in {"queued", "running"}:
            return row
        try:
            with task_lock(self.root, task_id):
                row = self.inspect(task_id)
                body = row["body"]
                if row["status"] not in {"queued", "running"}:
                    return row
                if row["status"] == "queued" and time.time()-body.get("queued_at", time.time()) < 60:
                    return row
                body["error_type"] = "WorkerInterrupted"
                body["finished"] = now()
                self.save(task_id, "interrupted", body)
        except ValueError:
            pass  # A live worker owns the lock.
        return self.inspect(task_id)

    def close_person_pending(self, task_id, decisions, *, expected_state_sha256, reviewer):
        from finmy.person_epg.event.closure import close_pending
        with worker_lock(self.root, task_id, blocking=False):
            row = self.inspect(task_id)
            if row['body'].get('kind') != 'person_event' or row['status'] not in {'partial', 'completed'}:
                raise ValueError('只有已结束的人物图可进行离线收尾')
            body = row['body']
            if body.get('disposition') == 'discarded':
                raise ValueError('请先恢复已舍弃草稿')
            state = close_pending(body['artifact_directory'], decisions,
                expected_state_sha256=expected_state_sha256, reviewer=reviewer)
            body.update(run_state=state, revised_at=state['updated_at'],
                        offline_revisions=state['offline_revisions'])
            self.save(task_id, person_task_status(state), body)
            return state

    def render_person(self, task_id):
        """Regenerate a saved native draft's HTML without starting a worker/model."""
        from finmy.person_epg.rendering import render_saved_event
        with worker_lock(self.root, task_id, blocking=False):
            row = self.inspect(task_id)
            if row['body'].get('kind') != 'person_event':
                raise ValueError('This task is not a person event')
            if row['status'] in {'ready', 'queued', 'running'}:
                raise ValueError('Wait for construction to stop before rendering')
            body = row['body']
            body['run_state'] = render_saved_event(body['artifact_directory'])
            self.save(task_id, row['status'], body)
            return body['run_state']['visualization']

    def run(self, task_id, executor=None, *, direct=False, allow_network=False):
        """Execute in this process. Direct supervisors claim ready rows under the same worker lock."""
        if direct and not allow_network and executor is None:
            raise ValueError('主管直接构建需要显式允许模型调用')
        task_path(self.root, task_id).mkdir(parents=True, exist_ok=True)
        with worker_lock(self.root, task_id, blocking=not direct):
            row = self.inspect(task_id)
            if direct:
                if row['status'] != 'ready' or row['body'].get('kind') != 'person_event':
                    raise ValueError('只能直接执行已冻结且等待启动的人物任务')
                row['body'].update(start_requested=now(), execution_entry='supervisor')
            elif row["status"] != "queued":
                return
            body = row["body"]
            directory = Path(body.get('artifact_directory') or task_path(self.root, task_id))
            started = time.monotonic()
            try:
                if not self.current(row):
                    raise ValueError("InputOrApprovalChanged")
                if body.get("kind") == "person_event":
                    check_person_code(body)
                elif code_version() != body["code"]:
                    raise ValueError("CodeChangedSinceTaskCreation")
                body.update(started=now(), pid=os.getpid())
                self.save(task_id, "running", body)
                directory.mkdir(parents=True, exist_ok=True)
                if body.get('kind') == 'person_event':
                    from finmy.person_epg.build import code_identity
                    if code_identity() != body['person_code']:
                        raise ValueError('CodeChangedSinceTaskCreation')
                if body.get('kind') != 'person_event':
                    write_json(directory / "input.json", body["input"])
                    write_json(directory / "config.json", {"builder_config": body["config"]})
                write_json(directory / "snapshot.json", body)
                if body.get('kind') == 'person_event':
                    result = (executor or execute_person_build)(body, directory)
                    if result.get('graph') is not None:
                        graph = result['graph']
                        if graph.get('schema_version') != body.get('graph_schema_version'):
                            raise ValueError('Build output protocol does not match the frozen task')
                        from finmy.person_epg.event.validation import check_graph
                        effective = body['input']
                        if result['state'].get('original_input_sha256'):
                            from finmy.person_epg.event.records import json_bytes, sha256
                            raw = (directory / 'input.json').read_bytes()
                            if (sha256(raw) != result['state']['input_sha256'] or
                                sha256(json_bytes(effective)) != result['state']['original_input_sha256']):
                                raise ValueError('Build input revision binding differs from its confirmed parent')
                            effective = json.loads(raw)
                        checks = check_graph(graph, effective, complete=False)
                        if any(i['code'] in {'SCHEMA_INVALID', 'INPUT_IDENTITY_CHANGED', 'SOURCE_METADATA_CHANGED',
                                             'SAMPLE_HASH_MISMATCH', 'QUOTE_MISMATCH'} for i in checks['issues']):
                            raise ValueError('Person output does not match the confirmed input')
                    body.update(run_state=result['state'], usage=result['state']['calls'],
                                run_directory=str(directory), elapsed_seconds=time.monotonic()-started, finished=now())
                    self.save(task_id,person_task_status(result['state']),body)
                    return
                result = (executor or execute_build)(body, directory)
                graph = result["graph"]
                validate_graph(graph)
                body.update(run_directory=result.get("run_directory"), usage=result.get("usage"),
                            elapsed_seconds=time.monotonic()-started, finished=now())
                # Binding to the frozen input is essential if materials changed during execution.
                gid = identifier("GRAPH-")
                with self.store.connection() as db:
                    db.execute("INSERT INTO graphs VALUES(?,?,?,?,?,?,?,?)",
                        (gid, row["event_id"], encoded(graph), digest(graph), None,
                         "构建草稿 · " + task_id, body["input_hash"], now()))
                    body["graph_id"] = gid
                    db.execute("UPDATE build_tasks SET status='completed',body=? WHERE id=?", (encoded(body), task_id))
            except Exception as exc:
                reason = str(exc) if isinstance(exc, ValueError) and str(exc) in {
                    "InputOrApprovalChanged", "CodeChangedSinceTaskCreation", "MissingProviderCredential"} else type(exc).__name__
                body.update(error_type=reason, elapsed_seconds=time.monotonic()-started, finished=now())
                # Do not write credential-bearing exception messages to the interface.
                self.save(task_id, "failed", body)


def execute_build(body, directory):
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
    from finmy.runner.build_only_runner import select_builder
    from finmy.runner.sparse_build_runner import load_inputs, preflight
    builder_class, config = select_builder(body["config"])
    inputs, _ = load_inputs(directory / "input.json")
    report = preflight(config, inputs)
    write_json(directory / "preflight.json", report)
    if not report["credential_present"]:
        raise ValueError("MissingProviderCredential")
    builder = builder_class(build_config=config)
    builder.run(inputs)
    run = Path(builder.save_dir)
    graph = graph_from_bytes((run / "FinalEventCascade.json").read_bytes())
    manifest = json.loads((run / "RunManifest.json").read_text())
    return {"graph": graph, "run_directory": str(run), "usage": manifest.get("usage")}


def execute_person_build(body, directory):
    from dotenv import load_dotenv
    from finmy.person_epg.build import run_event
    from finmy.person_epg.event.runtime import EventBuildConfig
    from finmy.dataset import within
    load_dotenv(ROOT / '.env', override=False)
    if body.get('graph_schema_version') != 'person-event-1.0':
        raise ValueError('Historical checkpoints cannot resume in the new person Event builder')
    config = EventBuildConfig.from_saved(body['person_config'])
    state = run_event(body['input'], directory, config, allow_network=True,
                      resume=body.get('resume', False), provenance=body['provenance'])
    graph = json.loads(within(directory,state['output']).read_text()) if state.get('output') else None
    if graph is not None and hashlib.sha256(within(directory,state['output']).read_bytes()).hexdigest() != state['graph_sha256']:
        raise ValueError('Saved person draft integrity mismatch')
    return {'state':state, 'graph':graph}


def person_task_status(state):
    """Project the three execution/result/render axes into the existing task list."""
    execution = state['execution_status']
    if execution != 'finished':
        return execution
    return {'draft':'completed', 'partial':'partial', 'none':'insufficient'}[state['result_status']]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--task", required=True)
    args = parser.parse_args()
    BuildController(Store(args.root)).run(args.task)
