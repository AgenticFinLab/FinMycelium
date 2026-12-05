"""Show the person drafts the team has explicitly picked for content review."""
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import streamlit as st

from finmy.dataset import dataset_root
from finmy.search.state import digest
from finmy.workbench.build_tasks import BuildController
from finmy.workbench.graph_collection import collect_package, parse_review, reviewed_artifacts, template_for_binding
from finmy.workbench.review_package import make_package, read_package
from finmy.workbench.review_record import check_recommendation, owner_decision
from finmy.workbench.review_revision import saved_recommendation
from finmy.workbench.review_selection import return_for_revision
from finmy.workbench.workflow import navigate


def _review_bundle(artifacts, selection=None):
    if selection is not None:
        _, files = make_package(selection['catalog'], selection, artifacts)
        return _zip(files)
    files = {name: artifacts[key] for key, name in [('epg', 'epg.json'), ('gantt', 'gantt.html'), ('input', 'input.json')]}
    files['review.md'] = template_for_binding(artifacts['binding']).encode()
    return _zip(files)


def _zip(files):
    buffer = BytesIO()
    with ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as archive:
        for name, raw in files.items():
            archive.writestr(name, raw)
    return buffer.getvalue()


def _package_panel(root, item):
    catalog = dict(item['catalog'], root=str(root))
    files = read_package(catalog, item)
    version = item['package_version']
    report = json.loads(files['checks.json'])['summary']
    st.caption(f"结构检查 · 错误 {report['errors']} · 警告 {report.get('warnings', 0)}")
    st.download_button('下载审核包', _zip(files), item['binding']['build_task_id']+'-review.zip',
                       mime='application/zip', on_click='ignore')
    with st.expander('查看送审文件'):
        for name in files:
            st.download_button(name, files[name], name, key='review-file-'+version+name, on_click='ignore')
    with st.expander('负责人审核'):
        prepared = saved_recommendation(catalog, item)
        if prepared is not None:
            st.caption('Codex 已完成此版本的审核，可直接查看报告并作决定。')
        saved = st.file_uploader('上传已填写的 review.md', type=['md'], key='shared-review-'+version)
        raw = saved.getvalue() if saved is not None else prepared
        if raw is None:
            return
        if len(raw) > 2*1024*1024:
            raise ValueError('审核记录过大')
        meta = parse_review(raw)
        if any(meta[k] != v for k, v in item['binding'].items()):
            raise ValueError('审核记录对应另一版本，请核对构建与哈希')
        outcome = meta['decision']
        key = version + '-' + digest(raw)
        if outcome == 'pending':
            check_recommendation(raw, item['binding'])
            label = '建议收录' if meta['recommendation'] == 'accept' else '建议退修'
            st.write(f"审核建议 · {label}")
            with st.expander('查看审核记录'):
                st.text(raw.decode('utf-8-sig'))
            outcome = st.radio('负责人决定', ['accepted', 'needs_revision'], index=None, horizontal=True,
                               format_func=lambda value: '收录' if value == 'accepted' else '退修',
                               key='owner-outcome-'+key)
            if outcome is None:
                return
        elif meta.get('recommendation') in {'accept', 'needs_revision'}:
            raise ValueError('Codex 的报告须保留 decision: pending，由负责人选择正式结论')
        elif outcome not in {'accepted', 'needs_revision'}:
            raise ValueError('请填写有效的审核建议或负责人结论')
        accept = outcome == 'accepted'
        approved = (meta['decision'] == 'pending' or
                    st.checkbox('我已逐项核对本事件的内容、证据与审核结论', key='shared-confirm-'+key+outcome))
        if st.button('正式收录' if accept else '退回此事件修订', disabled=not approved,
                     key='shared-decision-'+key+outcome, type='primary'):
            if meta['decision'] == 'pending':
                raw = owner_decision(raw, item['binding'], outcome)
            action = collect_package if accept else return_for_revision
            action(catalog, item, raw, confirmed=True)
            st.session_state['notice'] = '本事件已正式收录' if accept else '本事件已退回修订'
            st.rerun()


def person_review_panel(store, item):
    root = dataset_root(store.root)
    binding = item['binding']
    task_id = binding['build_task_id']
    st.write(f"{task_id} · 图 {binding['graph_sha256'][:12]} · 输入 {binding['input_sha256'][:12]}")
    if item.get('package_version'):
        try:
            _package_panel(root, item)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            st.error(str(exc))
        if any(row['id'] == task_id for row in BuildController(store).person_task_headers(root, item['catalog']['person_id'])):
            if st.button('打开送审构建'):
                navigate('任务', **{'task-selected': task_id, 'task_event_filter': '', 'ui-task-view': '待处理'})
        return
    controller = BuildController(store)
    try:
        row = controller.inspect(task_id)
    except ValueError:
        st.info('这台机器只有共享送审记录。请从保存草稿的工作台下载审核包。')
        return
    try:
        artifacts = reviewed_artifacts(row)
        if artifacts['binding'] != binding or Path(row['body']['catalog']['root']).resolve() != Path(root).resolve():
            raise ValueError('本机产物与送审版本不符，请到「数据集 → 人物事件」核对版本。')
        st.download_button('下载审核包', _review_bundle(artifacts, item), task_id+'-review.zip',
                           mime='application/zip', on_click='ignore')
        st.caption('压缩包内含事件图、Gantt、生效输入、原生检查和审核模板。完成后在构建任务中上传 review.md。')
    except (ValueError, OSError, KeyError) as exc:
        st.warning(str(exc))
    if st.button('打开送审构建'):
        navigate('任务', **{'task-selected': task_id, 'task_event_filter': '', 'ui-task-view': '待处理'})
