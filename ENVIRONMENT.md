# 环境配置与工作台启动

本手册供在自己电脑上参与 Person-EPG 构建的成员使用。负责人用 Codex 准备人物研究计划并确认范围。成员选择已确认的事件，完成检索、冻结材料、构建和送审。Codex 按版本给出审核建议，负责人逐事件决定收录或退修。

## 首次启动

使用 Linux 或 Windows 的 WSL2，在同一个 Linux 环境中安装 Python 3.12、Git 和 GitHub CLI（`gh`）。工作台使用 POSIX 文件锁。GitHub CLI 用于送审前的账号授权和创建 PR。[GitHub CLI 安装说明](https://cli.github.com/)

将 FinMycelium、EPG-dataset 和 lmbase 克隆到同一父目录。团队使用 FinMycelium 的 `person-epg-muhan` 分支和 EPG-dataset 的 `main`。已有 FinMycelium 检出可先在该仓库运行 `git fetch`、`git switch person-epg-muhan` 和 `git pull --ff-only`。成员需要 FinMycelium 和 lmbase 的读取权限，以及 EPG-dataset 的送审分支写权限。若私有仓库在首次克隆时提示登录，可先运行 `gh auth login --hostname github.com --git-protocol https --web`，然后用 `gh auth setup-git --hostname github.com` 配置 Git 凭据。工作台会复用这个账号。

```bash
git clone --branch person-epg-muhan https://github.com/AgenticFinLab/FinMycelium.git
git clone --branch main https://github.com/AgenticFinLab/EPG-dataset.git
git clone https://github.com/AgenticFinLab/lmbase.git
cd FinMycelium
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements-workbench.txt
python -m pip check
PYTHONPATH=../lmbase python -m finmy.workbench --dataset-root ../EPG-dataset --port 8537
```

在浏览器打开 `http://127.0.0.1:8537`。从「设置 → 接口与工作区」核对数据集根目录。工作台记住这次选择。下次从 FinMycelium 根目录激活环境，运行 `PYTHONPATH=../lmbase python -m finmy.workbench` 即可。开发演练可通过 `--dataset-root` 选择独立的开发数据集。

人物 Search 和 Builder 共用 lmbase 的托管 API 适配器。适配器导入 PyTorch，使用 CPU 版即可。`PYTHONPATH=../lmbase` 让工作台和构建子进程读取相邻仓库的适配器源码。可在启动前运行 `PYTHONPATH=../lmbase python -c "from finmy.model_api import ModelAPIInference"`，离线检验适配器依赖。普通事件 Sparse/Agent Builder 使用完整环境。本地向量模型有单独的可选依赖。[PyTorch CPU 安装](https://pytorch.org/get-started/previous-versions/) · [普通事件环境](docs/workflows/sparse-rag-build.md#install-and-configure) · [本地向量依赖](requirements-embedding.txt)

## 配置模型与检索

在「设置 → 接口与工作区」选择服务，输入 API Key，点击「保存到本机 .env」。首次保存会用根目录的 `.env.example` 建立本机配置。使用终端的成员也可复制该模板到 `.env` 再填写。启动终端中已有的同名环境变量优先生效。更新后新启动的工作进程读取配置。

| 使用场景 | 成员需要配置 |
| --- | --- |
| 默认人物 Search、Ark 向量与人物 Build | 一个 `ARK_API_KEY` 供三个环节使用。 |
| 公共检索 | 默认启用百度、博查、Exa，分别对应 `BAIDUSEARCH_API_KEY`、`BOCHA_API_KEY`、`EXA_API_KEY`。按已开通渠道在「设置 → 搜索默认配置」调整。 |
| 选用 TokenHub 模型 | 配置 `HUNYUAN_API_KEY`。区域有区别时在本机 `.env` 填写服务商给出的 `HUNYUAN_BASE_URL`。其他环节如继续使用 Ark，仍需 Ark 密钥。 |

设置页显示密钥的配置来源。保存密钥不产生模型或检索请求。新任务的模型和预算见[检索配置](configs/search.yml)与[人物构建操作](docs/person-epg/builder/usage.md)。

## 连接 GitHub

1. 打开「设置 → GitHub」。已在本机登录 `gh` 的成员点「检查连接」，查看账号和仓库权限。
2. 首次使用点「连接 GitHub」，在浏览器完成本人账号授权。若浏览器没有自动打开，在界面打开设备授权页并输入显示的一次性代码。完成后点「检查连接」。凭据由本机 GitHub CLI 管理。[GitHub CLI 登录](https://cli.github.com/manual/gh_auth_login)
3. 送审目标是 `AgenticFinLab/EPG-dataset`。工作台核对本地数据集 `origin` 的读取和推送地址，以及该账号的仓库写权限。若显示只读，请负责人为该账号开通数据集分支写权限。

## 从选择事件到交付

| 操作 | 完成标志 |
| --- | --- |
| 在「数据集 → 人物事件」选择人物、故事线和 Event，核对研究范围后启动 Search。 | 检索任务中能看到来源、原文片段和仍待解决的问题。 |
| 核对本次交接材料并冻结，准备并启动人物 Build。 | 构建使用可追溯的输入版本。完整草稿具备结构检查与同版本 Gantt。 |
| 在「任务中心 → 批量送审」勾选一个或多个事件，每个事件指定一个构建版本。可展开「本次提交文件」核对清单。 | 点击「送审并推送」后得到一个 PR 链接。推送中断时重新选择同一批版本，工作台复用原分支与 PR。 |
| 负责人合并送审 PR，将本地 EPG-dataset 同步到 `main` 最新提交。可在数据集检出运行 `git pull --ff-only origin main`，也可在工作台点「设置 → GitHub → 同步数据集 main」。 | [Codex 审核 Skill](skills/review-person-epg/SKILL.md) 读取同步后的送审包，对照原文修订、复审，并在本地备好最终版本和报告。负责人可在主管窗口逐事件确认版本和决定，由主管执行并回读回执，也可在「负责人审核」办理。[主管操作手册](docs/person-epg/workflow/supervisor-collection.md) |

每个送审包位于数据集的 `workbench/review/`，正式成果写入对应事件的 `epg/`。负责人把审核产生的目录、登记表和回执按项目 Git 流程提交。GitHub 上采纳送审 PR 只登记待审材料。审核标准、退修和收录见[人物工作流](docs/person-epg/workflow/4-review-and-collection.md)。
