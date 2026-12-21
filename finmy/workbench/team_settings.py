"""Local service credentials and GitHub settings for the member's own machine."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from dotenv import dotenv_values, set_key
import streamlit as st

from finmy.dataset import dataset_root
from finmy.local_environment import saved_key, shell_override
from finmy.search.summary import directory_lock
from .github_delivery import BrowserLogin, REPOSITORY, account

SERVICES = {'Ark': 'ARK_API_KEY', '百度搜索': 'BAIDUSEARCH_API_KEY', '博查': 'BOCHA_API_KEY',
            'Exa': 'EXA_API_KEY', 'TokenHub': 'HUNYUAN_API_KEY'}


def save_service_key(project, key, value):
    if key not in SERVICES.values() or not value.strip() or any(c in value for c in ('\0', '\r', '\n')):
        raise ValueError('请选择服务并填写单行 API Key')
    project = Path(project)
    target = project/'.env'
    with directory_lock(project):
        if target.is_symlink():
            raise ValueError('本地 .env 不能是符号链接')
        source = target if target.exists() else project/'.env.example'
        with NamedTemporaryFile(dir=project, prefix='.finmy-key-', delete=False) as temp:
            path = Path(temp.name)
        try:
            path.write_bytes(source.read_bytes() if source.is_file() else b'')
            set_key(str(path), key, value.strip())
            if dotenv_values(path).get(key) != value.strip():
                raise ValueError('密钥包含 .env 无法按原样读取的字符')
            path.chmod(0o600)
            path.replace(target)
            saved_key(target, key, value.strip())
        finally:
            path.unlink(missing_ok=True)


def services_panel(project):
    st.subheader('模型与检索服务')
    st.caption('默认人物流程使用 Ark。公共检索需要为选中的渠道分别配置密钥。')
    env_path = project/'.env'
    env = dotenv_values(env_path) if env_path.is_file() else {}
    rows = []
    for label, key in SERVICES.items():
        source = '本机 .env' if env.get(key) else '未配置'
        if shell_override(env_path, key):
            source = '进程环境' if os.environ[key] else '进程环境为空'
        rows.append({'服务': label, '密钥配置': source})
    st.dataframe(rows, hide_index=True, width='stretch')
    label = st.selectbox('配置服务', list(SERVICES), key='team-service')
    key = SERVICES[label]
    if shell_override(env_path, key):
        st.caption('当前由启动工作台的进程环境提供此项，可在启动终端更新。')
        return
    with st.form('team-key-form-'+key, clear_on_submit=True):
        value = st.text_input('新 API Key', type='password', autocomplete='off')
        if st.form_submit_button('保存到本机 .env'):
            try:
                save_service_key(project, key, value)
                st.session_state['notice'] = '密钥已保存，新启动的任务将读取本机配置'
                st.rerun()
            except (ValueError, OSError) as exc:
                st.error(str(exc))


@st.fragment(run_every=2)
def _login_progress(login):
    if login.process.poll() is not None:
        st.rerun()
    if login.code:
        st.code(login.code, language=None)
        st.link_button('打开 GitHub 设备授权页面', 'https://github.com/login/device')
    st.caption('请在浏览器用自己的 GitHub 账号完成授权。')


def github_panel(store):
    st.subheader('GitHub 账号')
    root = dataset_root(store.root)
    if not root:
        st.info('请先选择 EPG-dataset 的本地目录。')
        return
    st.caption('送审仓库 · '+REPOSITORY)
    session_key = 'github-login-'+str(root)
    account_key = 'github-account-'+str(root)
    login = st.session_state.get(session_key)
    if login and login.process.poll() is None:
        _login_progress(login)
    col1, col2 = st.columns(2)
    if col1.button('检查连接', key='team-check-github'):
        try:
            st.session_state[account_key] = account(root)
        except (ValueError, OSError, KeyError) as exc:
            st.session_state.pop(account_key, None)
            st.error(str(exc))
    if col2.button('连接 GitHub', disabled=bool(login and login.process.poll() is None)):
        try:
            st.session_state.pop(account_key, None)
            st.session_state[session_key] = BrowserLogin(root)
            st.rerun()
        except (ValueError, OSError) as exc:
            st.error(str(exc))
    if login and login.process.poll() not in (0, None):
        st.warning('GitHub 登录未完成，可以重新连接。')
    if user := st.session_state.get(account_key):
        st.write(f"账号 {user['login']} · 仓库权限 {user['permission']}")
        if user['permission'] not in {'ADMIN', 'MAINTAIN', 'WRITE'}:
            st.info('请联系仓库管理员开通 EPG-dataset 送审分支写权限。')

    if st.button('同步数据集 main', help='快进当前 main 并读取已合并的送审批次'):
        from .github_sync import sync_main
        try:
            commit = sync_main(root)
            st.success('已同步数据集 main · '+commit[:12])
        except (ValueError, OSError) as exc:
            st.error(str(exc))
