# 环境配置与工作台启动

本手册供在自己电脑上参与 Person-EPG 构建的成员使用。负责人用 Codex 准备人物研究计划并确认范围。成员选择已确认的事件，完成检索、冻结材料、构建和送审。Codex 按版本给出审核建议，负责人逐事件决定收录或退修。

**人物构建统一使用 FinMycelium 和 EPG-dataset 的 `main` 分支。** [首次安装](#首次启动) · [已有环境升级](#已有环境升级) · [启动工作台](#5-启动工作台) · [连接 GitHub](#连接-github)

## 选择环境

| 任务 | 安装入口 |
| --- | --- |
| 人物事件工作台、主管命令、审核与收录 | 本页的 `.venv` 和 `requirements-workbench.txt`。默认使用托管模型，CPU 即可 |
| 普通事件 Pipeline、Sparse / Agent Builder | [完整工程环境](docs/workflows/sparse-rag-build.md#install-and-configure)，单独使用 `.venv-full` 和 `requirements.txt` |
| 可选的本地 Qwen3 向量检索 | 另按[本地语义检索说明](docs/workflows/search-semantic-memory.md)配置权重、设备和可选依赖。默认 Ark 向量无需这一步 |

两种工程环境都从相邻的 `lmbase` 源码加载 API 适配器。直接安装整个 `lmbase` 会额外引入 `vllm` 等本地推理依赖，可能与工程的 Web 服务版本冲突。请在项目专用终端操作，保留旧任务使用的代码和环境。

## 首次启动

主管在同一环境可用[原生执行手册](docs/person-epg/workflow/supervisor-execution.md)处理本机任务，无需启动界面。只读[人物验收](docs/person-epg/workflow/6-person-closeout.md)无需外部服务密钥。同步数据集 main 只更新本机数据集，升级 FinMycelium 代码前要为未完成的检查点保留原代码版本。

### 1. 准备工具

- **Windows 原生（PowerShell）**　安装 Python 3.12、Git 和 GitHub CLI。按第 2 步并列克隆三个仓库，进入 FinMycelium 后使用下方的 [PowerShell 命令](#windows-原生启动)，跳过 Bash 环境配置。
- **Linux（含 Windows WSL2）**　在 Linux 终端安装 Python 3.12、`venv`、Git 和 GitHub CLI（`gh`）。例如在 Ubuntu 24.04 上可运行 `sudo apt update` 和 `sudo apt install python3.12 python3.12-venv git gh`。使用 WSL2 时，后续命令都在同一个 Linux 终端执行。
- **macOS（M 系列）**　建议使用 macOS 14 或更高版本。在 Mac 终端安装原生 arm64 的 Python 3.12、Git 和 GitHub CLI。已使用 Homebrew 的成员可运行 `brew install python@3.12 git gh`。运行 `python3.12 -c "import platform; print(platform.machine())"`，确认输出 `arm64` 后再创建虚拟环境。[Homebrew 的 Python 3.12](https://formulae.brew.sh/formula/python@3.12) · [PyTorch 对较早 macOS 的兼容记录](https://github.com/pytorch/pytorch/issues/177140)

### 2. 克隆三个仓库，创建虚拟环境

成员需要 FinMycelium 和 lmbase 的读取权限，以及 EPG-dataset 的送审分支写权限。若首次克隆时提示登录，运行 `gh auth login --hostname github.com --git-protocol https --web`，再用 `gh auth setup-git --hostname github.com` 配置 Git 凭据。工作台送审时会复用这个账号。[GitHub CLI 安装说明](https://cli.github.com/)

从准备存放项目的父目录开始，三个仓库并列存放。已有仓库可跳过对应的 `git clone` 命令。已有工作台的成员请先看[已有环境升级](#已有环境升级)。

```bash
git clone --branch main https://github.com/AgenticFinLab/FinMycelium.git
git clone --branch main https://github.com/AgenticFinLab/EPG-dataset.git
git clone https://github.com/AgenticFinLab/lmbase.git
cd FinMycelium
python3.12 -m venv .venv
source .venv/bin/activate
```

后续命令均在 FinMycelium 根目录运行。先用 `python -c "import sys; print(sys.executable)"` 确认解释器位于当前仓库的 `.venv`，避免误用父目录的共享环境。

### 3. 按系统安装 PyTorch

人物 Search 和 Build 通过 lmbase 调用托管模型，适配器需要导入 PyTorch，使用 CPU 即可。在刚激活的虚拟环境中执行对应系统的一条命令。[PyTorch 官方安装说明](https://pytorch.org/get-started/previous-versions/)

**Linux（含 Windows WSL2）**

```bash
python -m pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cpu
```

**macOS（M 系列）**

```bash
python -m pip install torch==2.10.0
```

### 4. 安装其余依赖并检查环境

Linux 与 macOS 从这里起使用相同命令。安装后运行 `pip check`，预期显示 `No broken requirements found.`。下方自检只导入模块、检查数据集目录锁和读取人物主表，无需 API Key。

```bash
python -m pip install -r requirements-workbench.txt
python -m pip check
export PYTHONPATH="$PWD/../lmbase"
python - <<'PY'
import sys
from pathlib import Path

import lmbase
import torch
from finmy.dataset import DatasetCatalog
from finmy.model_api import ModelAPIInference
from finmy.person_epg.supervisor import Supervisor
from finmy.search.summary import directory_lock
from finmy.workbench import app

adapter = Path(lmbase.__file__).resolve()
if not adapter.is_relative_to(Path("../lmbase").resolve()):
    raise SystemExit(f"请检查 PYTHONPATH，当前加载了 {adapter}")
catalog = DatasetCatalog("../EPG-dataset")
with directory_lock(catalog.root):
    people = catalog.people()
print("Python", sys.executable, "PyTorch", torch.__version__)
print("lmbase", adapter)
print("数据集", catalog.root, "人物数", len(people))
PY
```

核对输出中的解释器、相邻仓库路径和人物数。自检使用当前检出的主表，遇到空表或路径不符时先核对检出。扫描版 PDF 的 OCR 工具按需另装。

#### Windows 原生启动

建议把三个仓库放在本机 NTFS 磁盘的短路径下，避免审核包路径过长（`WinError 206`）。在 FinMycelium 根目录打开 PowerShell，首次安装执行以下命令。已有工作台环境只需更新 `requirements-workbench.txt` 中的依赖。

```powershell
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cpu
& .\.venv\Scripts\python.exe -m pip install -r requirements-workbench.txt
& .\.venv\Scripts\python.exe -m pip check
```

每次启动在同一终端执行以下命令，随后直接打开第 5 步的网址。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = (Resolve-Path ..\lmbase).Path
& .\.venv\Scripts\python.exe -m finmy.workbench --dataset-root ..\EPG-dataset --port 8537
```

Windows 用系统文件锁保护任务，用命名互斥量保护目录。WSL 使用 Linux 的 `flock`，两套锁互不可见，请勿同时写入同一工作区。运行涉及符号链接的测试还需要创建符号链接的权限（`WinError 1314`）。

### 5. 启动工作台

首次启动或重新打开终端，都可以在 FinMycelium 根目录运行以下命令。前两行也适用于[主管命令](docs/person-epg/workflow/supervisor-execution.md)，主管可以跳过启动工作台。

```bash
source .venv/bin/activate
export PYTHONPATH="$PWD/../lmbase"
python -m finmy.workbench --dataset-root ../EPG-dataset --port 8537
```

在浏览器打开 `http://127.0.0.1:8537`，在「设置 → 接口与工作区」确认本机数据集路径，再到「数据集 → 人物事件」查看列表。工作台会记住数据集位置。开发演练时选择独立的开发数据集。上述 `PYTHONPATH` 只在本终端和子进程中生效，关闭终端即可退出。

## 已有环境升级

只查看新分工和收录结果时，在工作台点击「设置 → GitHub → 同步数据集 main」即可。这一步只更新本机 EPG-dataset。需要更新工作台代码时再执行以下步骤。

**还有任务正在运行或需要从检查点续跑时，保留原代码、虚拟环境和任务目录。** 先用原版本完成或交接任务。需要并行使用新版时，在另一父目录按[首次安装](#首次启动)准备独立环境，核对工作台中的数据集路径。

**检查本机状态。** 关闭工作台，在三个仓库的共同父目录运行以下命令。若有未提交的修改、本地独有的提交或正在处理的送审分支，先与主管核对。

```bash
git -C FinMycelium status -sb
git -C EPG-dataset status -sb
```

**切换并更新主分支。** 以下命令适用于按本页克隆、远端名为 `origin` 的仓库。已在 `main` 的成员也可使用。遇到报错请保留本地工作，先核对分支与远端。

```bash
git -C FinMycelium fetch origin &&
git -C FinMycelium switch main &&
git -C FinMycelium pull --ff-only origin main &&
git -C EPG-dataset fetch origin &&
git -C EPG-dataset switch main &&
git -C EPG-dataset pull --ff-only origin main
```

**更新依赖并重启。** 在同一终端运行 `cd FinMycelium` 和 `source .venv/bin/activate`。如果还没有项目专用的 `.venv`，先按第 2、3 步创建、激活环境并安装 PyTorch。接着按[第 4 步](#4-安装其余依赖并检查环境)更新依赖并自检，再按[第 5 步](#5-启动工作台)启动。原有本机 `.env` 可继续使用。

## 环境排查

| 现象 | 先检查什么 |
| --- | --- |
| 导入 `lmbase` 失败，或工作台能打开但子进程找不到适配器 | 回到 FinMycelium 根目录，确认存在 `../lmbase/lmbase/inference/api_call.py`。在同一终端重新执行第 5 步前两行，再做第 4 步自检 |
| 缺少 `torch` 或安装时找不到匹配版本 | 核对 Python 3.12、系统架构及第 3 步对应的软件源。Mac M 系列使用原生 arm64 终端 |
| `pip check` 同时提到 `vllm`、`mcp` 与 FastAPI、Starlette 或 Uvicorn | 用 `python -m pip --version` 确认环境。保留原环境，在独立检出或新的虚拟环境路径按本页重装，后续激活相应路径。避免对共享环境直接升降级 |
| 人物主表、目录或权限异常 | 先确认 `../EPG-dataset/person-epg/people.csv` 和仓库所在路径，再检查本机写权限与 GitHub 送审权限 |

## 配置模型与检索

扫描 PDF 的本地文字识别使用 Poppler 的 `pdftoppm` 和 Tesseract。运行 `tesseract --list-langs` 确认包含英文 `eng`。普通文本 PDF 直接提取正文。[OCR 安装、页码和续读](docs/workflows/search-pdf-ocr.md)

在「设置 → 接口与工作区」选择服务，输入 API Key，点击「保存到本机 .env」。首次保存会用根目录的 `.env.example` 建立本机配置。使用终端的成员也可复制该模板到 `.env` 再填写。启动终端中已有的同名环境变量优先生效。更新后新启动的工作进程读取配置。

| 使用场景 | 成员需要配置 |
| --- | --- |
| 默认人物 Search、Ark 向量与人物 Build | 一个 `ARK_API_KEY` 供三个环节使用。 |
| 公共检索 | 默认启用百度、博查、Exa，分别对应 `BAIDUSEARCH_API_KEY`、`BOCHA_API_KEY`、`EXA_API_KEY`。按已开通渠道在「设置 → 搜索默认配置」调整。 |
| 选用 TokenHub 模型 | 配置 `HUNYUAN_API_KEY`。区域有区别时在本机 `.env` 填写服务商给出的 `HUNYUAN_BASE_URL`。其他环节如继续使用 Ark，仍需 Ark 密钥。 |

成员升级后，在「设置」核对研究策略、自适应阅读、模型和额度。默认不启用渠道退避。新任务可分别设置来源抓取、搜索渠道及方舟向量超时。恢复旧任务时以任务页显示的配置为准。[检索参数与计量](docs/person-epg/search/4-execution-and-workbench.md)

设置页显示密钥的配置来源。保存密钥不产生模型或检索请求。新任务的模型和预算见[检索配置](configs/search.yml)与[人物构建操作](docs/person-epg/builder/usage.md)。

## 连接 GitHub

1. 打开「设置 → GitHub」。已在本机登录 `gh` 的成员点「检查连接」，查看账号和仓库权限。
2. 首次使用点「连接 GitHub」，在浏览器完成本人账号授权。若浏览器没有自动打开，在界面打开设备授权页并输入显示的一次性代码。完成后点「检查连接」。凭据由本机 GitHub CLI 管理。[GitHub CLI 登录](https://cli.github.com/manual/gh_auth_login)
3. 送审目标是 `AgenticFinLab/EPG-dataset`。工作台核对本地数据集 `origin` 的读取和推送地址，以及该账号的仓库写权限。若显示只读，请负责人为该账号开通数据集分支写权限。

## 从选择事件到交付

主管在 `person-epg/<人物>/events.csv` 的 `owner` 列登记负责人。分工或收录结果推送到 EPG-dataset 的 `main` 后，成员在「设置 → GitHub」点击「同步数据集 main」，再打开「数据集 → 人物事件」。「负责人」显示登记的成员，空值显示「未分配」。正式收录的事件在「事件图」列显示「已收录」。

| 操作 | 完成标志 |
| --- | --- |
| 在「数据集 → 人物事件」选择人物、故事线和 Event，核对研究范围后启动 Search。 | 检索任务中能看到来源、原文片段和仍待解决的问题。 |
| 核对本次交接材料并冻结，准备并启动人物 Build。 | 构建使用可追溯的输入版本。完整草稿具备结构检查与同版本 Gantt。 |
| 在「任务中心 → 批量送审」选择一个或多个事件，每个事件选一个构建版本。完整草稿显示“待内容审核”，停止且已保存部分图的任务显示“待收尾”。可展开「本次提交文件」检查文件数、大小和路径。 | 点击「送审并推送」得到一个 EPG-dataset PR。已有 partial 可直接选送；同批次重试复用原 PR。成员拿到链接后即可继续构建其他事件。 |
| 主管检出成员 PR，在原分支逐事件审核并交回报告或收尾记录。负责人看清单、确认各事件处理结果并亲自合并。 | 主管同步数据集 main，按获准的版本收录或退修，回报路径、回执及提交号。仍需续建的事件保留在待审区。[主管操作手册](docs/person-epg/workflow/supervisor-collection.md) |

选中已收录事件，可直接查看正式事件图、按来源阅读冻结的构建材料，或打开审核报告。任务中心会把能追溯到正式图的原始构建显示为「已收录」或「修订后已收录」。从构建详情点击「查看正式成果」即可回到该事件。

在「任务中心 → 运行记录」查看每次 Search 或 Build 的费用。打开任务并展开「任务费用」，可以看到各服务回报的金额、按用量估算的金额和待计价项。人物 Build 包含自己触发的补搜，前置 Search 单独列账。人民币和美元分开显示。[计价说明](docs/workflows/event-workbench.md#task-costs)

成员交付和主管审核记录位于 `workbench/review/`。正式收录后，事件的 `epg/` 有同版图、Gantt 和正式报告。[审核与收录](docs/person-epg/workflow/4-review-and-collection.md)
