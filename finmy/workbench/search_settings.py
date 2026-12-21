"""Reusable search defaults; never run services from settings."""
from pathlib import Path
import streamlit as st

from finmy.search.embedding import ARK_MODEL
from finmy.search.state import SearchConfig
from finmy.search.semantic_memory import strict_embedding_issue
from finmy.workbench.model_picker import model_picker
from finmy.workbench.search_defaults import BUDGET_FIELDS, clear_search_controls, load_defaults, request_preview, save_preferences, with_embedding


def research_policy_panel(config, *, key):
    direction = config['research_direction']
    v2 = direction.get('enabled') and direction.get('version') == 'v2'
    if v2:
        embedding = direction.get('embedding', {})
        current = embedding.get('provider', 'local_qwen') if embedding.get('enabled') else 'off'
        choices = {'off': '关闭', 'local_qwen': '本地 Qwen3-Embedding-8B',
                   'ark': '火山方舟 · ' + ARK_MODEL}
        selected = st.selectbox('语义向量比较', list(choices), index=list(choices).index(current),
                                format_func=choices.__getitem__, key=key+'-provider',
                                help='比较研究问题、已有记忆和候选事实。方舟在任务启动后向云端发送文本并按量计费。')
        if selected != current:
            direction = with_embedding(direction, selected != 'off', selected if selected != 'off' else None)
        if selected == 'ark':
            embedded = direction.get('embedding', {})
            timeout = st.number_input('向量请求超时（秒）', min_value=1,
                value=embedded.get('timeout', 10), key=key+'-timeout')
            direction = {**direction, 'embedding': {**embedded, 'timeout': timeout}}
    features = [name for name, active in (
        ('问题驱动研究', v2 and direction.get('question_driven')),
        ('向量记忆', v2 and direction.get('embedding', {}).get('enabled')),
        ('自适应阅读', config['adaptive_reading'].get('enabled')),
    ) if active]
    if features:
        st.caption('已启用' + '、'.join(features))
    with st.popover('查看检索策略'):
        st.json({'retrieval': config['retrieval'], 'memory_mode': config['memory_mode'],
                 'research_direction': direction, 'adaptive_reading': config['adaptive_reading']})
    issue = strict_embedding_issue(direction, env_file=Path(__file__).resolve().parents[2]/'.env')
    if issue:
        st.warning(issue)
    return direction


def search_settings(store):
    path = store.root / "search" / "profile.json"
    defaults = load_defaults(path)
    model = model_picker(defaults.get("lm_name") or "", "ui-default-search-model", purpose="search", label="默认搜索模型")
    direction = research_policy_panel(defaults, key='ui-default-search-embedding')
    with st.form("search-defaults"):
        providers = st.multiselect("默认搜索服务", ["baidu", "bocha", "exa"], default=defaults["providers"])
        limits = defaults['max_results']
        counts = dict(limits) if isinstance(limits, dict) else {p: limits for p in ('baidu', 'bocha', 'exa')}
        for provider, label in [('baidu', '百度'), ('bocha', '博查'), ('exa', 'Exa')]:
            counts[provider] = st.number_input(label+' 每次查询结果上限', min_value=1, max_value=50,
                value=counts.get(provider, SearchConfig().results_for(provider)))
        values = {'max_results': counts, 'provider_backoff': st.checkbox(
            '连续连接失败时允许单个渠道短暂退避', value=defaults['provider_backoff'],
            help='默认关闭。连续三次连接错误后，其他渠道已有结果时最多暂缓一轮，随后再次尝试。')}
        columns = st.columns(2)
        for i, (key, label) in enumerate(BUDGET_FIELDS):
            values[key] = columns[i % 2].number_input(label, min_value=1, value=defaults[key])
        output_tokens = st.number_input('模型单次输出 token 上限', min_value=1,
            value=defaults['generation_config'].get('max_tokens', SearchConfig().generation_config['max_tokens']))
        values['generation_config'] = {**defaults['generation_config'], 'max_tokens':output_tokens}
        st.caption('默认 Ark DeepSeek 的输出上限包含思考与答案；各任务仍累计计数，不要求用满预算。')
        with st.expander('模型预设请求参数'):
            try:
                st.json(request_preview(model, values['generation_config']))
            except ValueError as exc:
                st.caption(str(exc))
        st.caption("创建检索时可覆盖本次参数；已有任务保持原配置。")
        if st.form_submit_button("保存搜索默认配置", type="primary", icon=":material/save:"):
            try:
                embedding = direction.get('embedding', {}) if direction != defaults['research_direction'] else {}
                save_preferences(path, {**values, "providers": providers, "lm_name": model or None},
                                 embedding_enabled=embedding.get('enabled'), embedding_provider=embedding.get('provider'),
                                 embedding_timeout=embedding.get('timeout') if embedding.get('provider') == 'ark' else None)
                # The next new task adopts these defaults; research drafts are retained.
                clear_search_controls(st.session_state)
                st.success("搜索默认配置已保存；新任务将采用这些默认值")
            except (ValueError, TypeError) as exc:
                st.error(str(exc))
