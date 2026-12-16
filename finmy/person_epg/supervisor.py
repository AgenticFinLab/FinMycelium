"""Run one scoped Person Event in the foreground, using the team's native task records."""
import argparse
from dataclasses import asdict
from functools import cached_property
import json
from pathlib import Path

from finmy.dataset import (DatasetCatalog, confirm_scope, dataset_root, goal_routes, output_directory,
                           save_dataset_root, search_task, select_target, selected_goal, target_digest,
                           validate_target_confirmation)
from finmy.local_environment import load_search_environment
from finmy.search.control import SearchController, task_lock
from finmy.search.handoff import presentation_counts
from finmy.search.state import SearchConfig, digest as search_digest
from finmy.search.receipt import cumulative_usage, parent_chain
from finmy.search.recovery import binding, successor
from finmy.workbench.build_tasks import BuildController, ROOT
from finmy.workbench.catalog_actions import search_collection
from finmy.workbench.domain import digest
from finmy.workbench.records import search_config
from finmy.workbench.review_intake import member_binding
from finmy.workbench.search_bridge import create_catalog_search
from finmy.workbench.search_defaults import load_defaults
from finmy.workbench.store import Store
from finmy.workbench.task_cost import build_cost
from .event.runtime import kimi_workbench_config
from .input import freeze_search_input
from .progress import inspect_progress


def scope_for(selection):
    return dict(period=selection['period'], include=selection['scope_include'], exclude=selection['scope_exclude'])


def identity(catalog):
    return tuple(catalog[k] for k in ('root', 'kind', 'person_id', 'storyline_id', 'event_id', 'event_dir'))


def scope_digest(selection):
    task = search_task(selection, **scope_for(selection))
    # The request hash deliberately omits the catalog and its volatile snapshot metadata.
    target = target_digest(task)
    if target:
        task['target_sha256'] = target
    task.pop('catalog')
    return digest(dict(identity=identity(selection), task=task))


def selection_ids(catalog):
    result = dict(target_id=catalog.get('target_id'))
    if catalog.get('goal_id'):
        result['goal_id'] = catalog['goal_id']
    return result


def scope_preview(task):
    catalog = task['catalog']
    result = dict(scope=task['research_scope'], **selection_ids(catalog),
                  research_target=catalog.get('research_target'), core_questions=task.get('core_questions', []),
                  target_sources=catalog['source_leads'] if catalog.get('research_target') else [],
                  target_sha256=target_digest(task))
    if catalog.get('goal_id'):
        result.update(simulation_goal=catalog['simulation_goal'], simulation_route=catalog['simulation_route'])
    return result


def search_summary(tid, data):
    chain = parent_chain(data['task'])
    return dict(search_id=tid, parents=chain, cumulative_usage=cumulative_usage(data['usage'], chain),
                event=data['task']['catalog']['event_id'], **selection_ids(data['task']['catalog']),
                status=data['status'],
                reason=data.get('stop_reason'), usage=data.get('usage'), revision=data.get('handoff_revision'))


class Supervisor:
    def __init__(self, dataset, person, event, *, target_id=None, goal_id=None, env_file=None):
        self.catalog = DatasetCatalog(dataset)
        self.event = self.catalog.select(event, person)
        self.target_id = target_id
        self.goal_id = goal_id
        self.root = self.catalog.root
        self.workspace = output_directory(self.root, 'workbench')
        if self.workspace != self.root / 'output/workbench':
            raise ValueError('主管工作区不能重定向')
        self.env_file = env_file or ROOT / '.env'
        self.searches = SearchController(self.workspace/'search', env_file=self.env_file)

    @cached_property
    def selection(self):
        if self.event.get('research_targets') and self.target_id is None:
            raise ValueError('请在子命令前用 --target-id 选择一个行为目标或 general')
        if self.event.get('simulation_goals') and self.target_id != 'general' and self.goal_id is None:
            raise ValueError('个人行为目标需要在子命令前用 --goal-id 明确模拟用途')
        return select_target(self.event, self.target_id, self.goal_id)

    def plan(self):
        s = self.event
        result = dict(person=s['person_id'], person_name=s['person_name'], storyline=s['storyline_id'],
                      event=s['event_id'], name=s['event_name'], owner=s['event_row'].get('owner'),
                      status=s['event_row'].get('status'))
        if s.get('research_targets') and self.target_id is None:
            if s.get('simulation_goals') and self.goal_id is None:
                return dict(result, goal_id=None, target_id=None, simulation_goals=s['simulation_goals'],
                            next_step='请在 plan 前加 --goal-id <用途 ID>，或单独用 --target-id general。')
            result.update(target_id=None, research_targets=s['research_targets'], target_sources=s['target_sources'])
            if self.goal_id is not None:
                return dict(result, goal_id=self.goal_id,
                            simulation_goal=selected_goal(s.get('simulation_goals', []), self.goal_id),
                            goal_routes=goal_routes(s, self.goal_id),
                            goal_coverage=self.catalog.goal_coverage(s['person_id'], self.goal_id),
                            next_step='保留 --goal-id，再用 --target-id 选择 candidate 或 verify 对应的目标。')
            return dict(result, next_step='请在 plan 前加 --target-id <目标 ID> 或 --target-id general。background 仅作背景。')
        s = self.selection
        profile = load_defaults(self.searches.root / 'profile.json')
        prior = search_collection(s)
        collected = None
        if prior and 'builder-input.json' in prior['files']:
            original = prior['manifest']['catalog']
            collected = dict(manifest_sha256=prior['sha256'],
                             path=str(prior['directory']/'builder-input.json'),
                             **selection_ids(original), target_sha256=original.get('target_sha256'),
                             scope=prior['manifest'].get('research_scope'))
        return dict(result, **scope_preview(search_task(s, **scope_for(s))), scope_sha256=scope_digest(s),
                    search=search_config(profile), build=asdict(kimi_workbench_config()), collected=collected)

    def _builds(self, *, create=False):
        configured = dataset_root(self.workspace)
        if configured and Path(configured).resolve() != self.root:
            raise ValueError('已有工作区指向不同数据集')
        if not create and not (self.workspace/'workbench.sqlite3').is_file():
            raise ValueError('本机还没有构建记录')
        store = Store(self.workspace)
        if not configured:
            save_dataset_root(self.workspace, self.root)
        return BuildController(store)

    def _active_event(self):
        s = self.selection
        live = self.catalog.select(s['event_id'], s['person_id'])
        if live['event_row'].get('status') == 'accepted':
            raise ValueError('该事件已有正式收录，保留现有结果')
        if scope_digest(s) != scope_digest(select_target(live, self.target_id, self.goal_id)):
            raise ValueError('目录范围已变化，请重新预览')

    def _same_event(self, tid):
        data = self.searches.inspect(tid)
        previous = data['task'].get('catalog', {})
        if any(previous.get(k) != self.selection[k] for k in ('root','kind','person_id','event_id')):
            raise ValueError('检索任务与所选事件不一致')
        return data

    def _scope_changed(self, task):
        validate_target_confirmation(task)
        return (identity(task['catalog']) != identity(self.selection)
                or scope_digest(task['catalog']) != scope_digest(self.selection)
                or task['research_scope'] != scope_for(self.selection))

    def _search(self, tid):
        data = self._same_event(tid)
        if self._scope_changed(data['task']):
            raise ValueError('检索任务与所选事件或当前范围不一致')
        return data

    def prepare_search(self, expected):
        self._active_event()
        if scope_digest(self.selection) != expected:
            raise ValueError('请按 plan 返回的研究范围指纹确认')
        with task_lock(self.workspace/'supervisor', digest(identity(self.selection))):
            for tid in self.searches.tasks():
                p = self.searches.root / tid / 'runs/initial/run.json'
                data = json.loads(p.read_bytes())
                catalog = data['task'].get('catalog') or {}
                if (catalog.get('kind') == 'person_event' and catalog.get('person_id') == self.selection['person_id']
                        and catalog.get('event_id') == self.selection['event_id']
                        and data.get('build_disposition') != 'excluded'):
                    raise ValueError('已有检索任务，先核对原任务 ' + tid)
            profile = load_defaults(self.searches.root/'profile.json')
            tid = create_catalog_search(None, self.searches, self.selection, SearchConfig(**profile), 'agent',
                                        **scope_for(self.selection), confirmed=True, supervisor=True)
        return search_summary(tid, self._search(tid))

    def search(self, tid, *, allow_network=False):
        self._active_event()
        if not allow_network:
            raise ValueError('运行或续跑检索需要 --allow-network')
        current = self._search(tid)
        if current['status'] in ('finished','insufficient') or current.get('build_disposition') == 'excluded':
            raise ValueError('检索已结束或退出构建，请先检查已有材料')
        if not current['config']['allow_network']:
            self.searches.configure(tid, dict(allow_network=True))
        self.searches.start(tid, foreground=True)
        return search_summary(tid, self._search(tid))

    def materials(self, tid):
        data = self._same_event(tid)
        selection = data.get('selection') or {}
        raw = data.get('builder_input') or {}
        samples = raw.get('samples', [])
        info = dict(search_summary(tid, data), samples=len(samples), characters=sum(len(s['content']) for s in samples),
                    presentation=presentation_counts(selection),
                    coverage=selection.get('scope_coverage'), gaps=selection.get('gaps', []), ready=False)
        task = data['task']
        info.update(scope_preview(task), config=search_config(data['config']), lineage_limits=task.get('lineage_limits'),
                    parent_sha256=search_digest(binding(tid, data)), scope_changed=self._scope_changed(task),
                    requirements=(data.get('scope_contract') or {}).get('requirements', []),
                    sources_path=str(self.searches.root/tid/'sources'),
                    reading_totals=data.get('reading_totals', {}),
                    provider_health=data.get('provider_health', {}))
        revision = data.get('handoff_revision')
        if revision and revision.isalnum():
            folder = self.searches.root/tid/'runs/initial/handoffs'/revision
            info.update(input_path=str(folder/'builder_input.json'), selection_path=str(folder/'selection.json'))
        if info['scope_changed']:
            proposed = scope_preview(search_task(self.selection, **scope_for(self.selection)))
            return dict(info, proposed=proposed, blocker='原范围已变化，请核对新范围后准备独立后继')
        if data['status'] not in {'finished','insufficient','limit','failed'} or not samples:
            return info
        try:
            bundle, provenance = freeze_search_input(self.searches, tid, confirmed=True)
        except ValueError as exc:
            info['blocker'] = str(exc)
            return info
        info.update(ready=True, material_sha256=digest(dict(input=bundle, provenance=provenance)))
        return info

    def reassemble(self, tid, parent, max_chars, *, expand_context=False):
        self._active_event()
        if not parent or max_chars <= 0:
            raise ValueError('重组需要原交接指纹和正字符上限')
        with task_lock(self.workspace/'supervisor', digest(identity(self.selection))):
            self._search(tid)
            self.searches.reassemble(tid, max_chars, expand_context=expand_context, expected_parent=parent)
        return self.materials(tid)

    def recover(self, tid, parent, expected_scope, note, *, review=None,
                changed_scope=False, model_ceiling=None, search_ceiling=None):
        self._active_event()
        if scope_digest(self.selection) != expected_scope:
            raise ValueError('请按 plan 返回的研究范围指纹确认')
        with task_lock(self.workspace/'supervisor', digest(identity(self.selection))):
            old = self._same_event(tid)['task']
            changed = self._scope_changed(old)
            if changed != changed_scope:
                raise ValueError('研究范围变更必须按新范围显式确认')
            task = search_task(self.selection, **scope_for(self.selection))
            confirm_scope(task, basis='Supervisor confirmed successor scope')
            profile = SearchConfig(**load_defaults(self.searches.root/'profile.json'))
            new = successor(self.searches, tid, parent, task, profile, note=note, review=review,
                            changed_scope=changed, model_ceiling=model_ceiling, search_ceiling=search_ceiling)
        return self.materials(new)

    def _new_build(self):
        builds = self._builds(create=True)
        prior = [r for r in builds.tasks(self.selection['event_id'])
                 if r['body'].get('kind') == 'person_event' and r['body'].get('disposition') != 'discarded'
                 and r['status'] != 'cancelled']
        if prior:
            raise ValueError('已有构建，请先检查原任务 ' + prior[0]['id'])
        return builds

    def use_collected(self, manifest, note):
        self._active_event()
        if not note.strip() or not manifest:
            raise ValueError('需要核对初始交接并记录确认说明')
        with task_lock(self.workspace/'supervisor', digest(identity(self.selection))):
            builds = self._new_build()
            bid = builds.create_person_from_collection(
                self.selection, asdict(kimi_workbench_config()), expected_manifest=manifest, confirmed=True,
                supervisor_confirmation=note, supervisor_scope=scope_digest(self.selection))
        return self.status(builds, bid)

    def freeze(self, tid, revision, material, note):
        self._active_event()
        if not note.strip() or not revision or not material:
            raise ValueError('冻结需要已核对的版本、材料指纹和说明')
        self._search(tid)
        with task_lock(self.workspace/'supervisor', digest(identity(self.selection))):
            builds = self._new_build()
            bid = builds.create_person(self.searches, tid, asdict(kimi_workbench_config()), confirmed=True,
                expected_revision=revision, expected_material=material, confirmation_note=note)
        return self.status(builds, bid)

    def _row(self, builds, bid):
        row = builds.inspect(bid)
        body = row['body']
        if (body.get('kind') != 'person_event' or identity(body['catalog']) != identity(self.selection)
                or row['event_id'] != self.selection['event_id']
                or Path(body['artifact_directory']).resolve() != self.root/'output/builds'/bid):
            raise ValueError('构建任务与事件身份或本机产物目录不一致')
        return row

    def status(self, builds, bid):
        row = self._row(builds, bid)
        body = row['body']
        path = Path(body['artifact_directory'])
        info = dict(event=row['event_id'], **selection_ids(body['catalog']),
                    build_id=bid, status=row['status'], directory=str(path),
                    search_id=body['provenance'].get('search_task_id'), input_hash=body['input_hash'],
                    config=body['person_config'], error_type=body.get('error_type'))
        if (path/'state.json').is_file():
            info['progress'] = inspect_progress(path)
            info['cost'] = build_cost(self.workspace, row)
        return info

    def build(self, bid, *, allow_network=False, resume=False, executor=None):
        self._active_event()
        if not allow_network and executor is None:
            raise ValueError('直接构建或续建需要 --allow-network')
        builds = self._builds()
        row = self._row(builds, bid)
        body = row['body']
        saved = body['provenance'].get('supervisor_scope')
        if saved is None and 'description' in body['catalog']:
            saved = scope_digest(body['catalog'])
        if (saved != scope_digest(self.selection)
                or body['input']['user_query']['extras']['person_event']['scope'] != scope_for(self.selection)):
            raise ValueError('目录已变化，先核对冻结范围')
        if executor is None:
            load_search_environment(self.env_file)
        if resume:
            if row['status'] == 'running':
                builds.reconcile(bid)
            builds.prepare_person_resume(bid)
        builds.run(bid, executor=executor, direct=True, allow_network=allow_network)
        return self.status(builds, bid)

    def handoff(self, bid):
        builds = self._builds()
        row = self._row(builds, bid)
        if row['body'].get('disposition') == 'discarded':
            raise ValueError('已舍弃的版本不能交接')
        binding = member_binding(row)
        directory = Path(row['body']['artifact_directory'])
        return dict(event=row['event_id'], **selection_ids(row['body']['catalog']),
                    build_id=bid, binding=binding, input_directory=str(directory),
                    confirmation=row['body'].get('provenance', {}).get('supervisor_confirmation'),
                    inspect=['python', 'skills/review-person-epg/scripts/review_event.py', str(directory)],
                    template='skills/review-person-epg/references/launch-template.md',
                    progress=inspect_progress(directory, detail=True))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', required=True, type=Path)
    parser.add_argument('--person', required=True)
    parser.add_argument('--event', required=True)
    parser.add_argument('--goal-id', help='模拟用途 ID。对新版目标先用 plan 查看用途，再查看候选与情境覆盖。')
    parser.add_argument('--target-id', help='行为目标 ID 或 general。省略时 plan 列出候选。')
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('plan')
    actions.add_parser('prepare-search').add_argument('--scope-sha256', required=True)
    collected = actions.add_parser('use-collected')
    collected.add_argument('--manifest-sha256', required=True)
    collected.add_argument('--note', required=True)
    for action in ('reassemble','recheck','prepare-supplement'):
        sub = actions.add_parser(action)
        sub.add_argument('task_id')
        sub.add_argument('--parent-sha256', required=True)
        if action == 'reassemble':
            sub.add_argument('--max-chars', required=True, type=int)
            sub.add_argument('--expand-context', action='store_true')
        else:
            sub.add_argument('--scope-sha256', required=True)
            sub.add_argument('--note', required=True)
            if action == 'recheck':
                sub.add_argument('--review-json', required=True, type=Path)
            else:
                sub.add_argument('--changed-scope', action='store_true')
                sub.add_argument('--model-ceiling', type=int)
                sub.add_argument('--search-ceiling', type=int)
    for action in ('search','materials','freeze','build','resume','status','handoff'):
        sub = actions.add_parser(action)
        sub.add_argument('task_id')
        if action in ('search','build','resume'):
            sub.add_argument('--allow-network', action='store_true', required=True)
            sub.add_argument('--env-file', type=Path)
        if action == 'freeze':
            sub.add_argument('--revision', required=True)
            sub.add_argument('--material-sha256', required=True)
            sub.add_argument('--note', required=True)
    args = parser.parse_args(argv)
    try:
        sup = Supervisor(args.dataset, args.person, args.event, target_id=args.target_id, goal_id=args.goal_id,
                         env_file=getattr(args,'env_file',None))
        if args.action == 'plan':
            result = sup.plan()
        elif args.action == 'prepare-search':
            result = sup.prepare_search(args.scope_sha256)
        elif args.action == 'reassemble':
            result = sup.reassemble(args.task_id, args.parent_sha256, args.max_chars,
                                    expand_context=args.expand_context)
        elif args.action == 'recheck':
            checks = json.loads(args.review_json.read_bytes())
            if not isinstance(checks,dict):
                raise ValueError('需要补核清单对象')
            result = sup.recover(args.task_id, args.parent_sha256, args.scope_sha256, args.note, review=checks)
        elif args.action == 'prepare-supplement':
            result = sup.recover(args.task_id, args.parent_sha256, args.scope_sha256, args.note,
                                 changed_scope=args.changed_scope, model_ceiling=args.model_ceiling,
                                 search_ceiling=args.search_ceiling)
        elif args.action == 'search':
            result = sup.search(args.task_id, allow_network=args.allow_network)
        elif args.action == 'use-collected':
            result = sup.use_collected(args.manifest_sha256, args.note)
        elif args.action == 'freeze':
            result = sup.freeze(args.task_id, args.revision, args.material_sha256, args.note)
        elif args.action == 'materials':
            result = sup.materials(args.task_id)
        elif args.action == 'handoff':
            result = sup.handoff(args.task_id)
        elif args.action == 'status':
            result = sup.status(sup._builds(), args.task_id)
        else:
            result = sup.build(args.task_id, allow_network=args.allow_network, resume=args.action=='resume')
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get('status') in ('failed','interrupted','limit') else 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
