# LDA — 开发 Agent 规范

适用于在本仓库工作的所有 AI Agent（Developer、Reviewer、Tester）。通用协作规则以用户全局规则为准，本文只写本项目特有的约束。当前状态、路线图和决策见 [docs/HANDOFF.md](docs/HANDOFF.md)；文档索引见 [docs/README.md](docs/README.md)。

## 工作区与环境

- `main` 是已发布版本所在分支，只接收经过测试和审查的合并。开发一律在独立 Orca worktree 的分支上进行，不直接改主检出目录。
- Orca 侧栏结构：主管工作区（主检出目录，“LDA·项目主管”）保持置顶，不改动；另有一个常驻的未置顶开发工作区“LDA·开发”（分支 `CurlyWANG/brant`），不随任务删除。Orca 不在项目下列出置顶工作区，项目下没有未置顶工作区时整个项目会从 Projects 列表消失。清理验证或任务工作区时，至少保留这一个。
- 任务工作区按树状挂在“LDA·开发”下：每个开发、审查或验证任务建一个子工作区，`orca worktree create --name <任务名> --parent-worktree "path:<LDA·开发 的路径>" ...`，再用 `worker-start --worktree <该子工作区选择器>` 放入 worker。不要用 `worker-start --worktree new-child`，它会挂在置顶的主管工作区下。子工作区名写清阶段和任务（如“v4.1-硬件修复”“alpha15-审查”），每个工作区用 `orca worktree set --comment` 写一句备注：主管工作区写角色，“LDA·开发”写当前阶段，任务子工作区写任务内容和进展；状态变化时更新备注。任务合并或放弃后删除该子工作区（备注随之删除），并用 `git branch -d` 删除它的分支（放弃的分支确认后用 `-D`），父节点保留。
- 新 worktree 由 `orca.yaml` 自动运行 `tools/dev/setup_worktree.sh`：按 `requirements-lock.txt` 建本目录自己的 `.venv`，并建 `.lda-home/`。手工检出时自己运行一次。
- 测试：`tools/dev/run_tests.sh`（参数传给 pytest，例如 `-k calibration -q`）。macOS 上全量约 9 分钟，开发中先跑相关测试，提交前跑全量。
- 仿真运行：`tools/dev/run_simulation.sh`，设置、协议、硬件配置和日志写入本目录 `.lda-home/`，不碰本机真实 LDA 设置。

## 角色与模型

| 角色 | Agent 与模型 |
|---|---|
| Project Manager（主管本人） | Claude：Opus 5.5（`claude-opus-5-5`）或 Fable 5.2（`claude-fable-5-2`） |
| Developer（写代码） | `--agent codex --model gpt-6.3-astra` |
| Reviewer / Tester（检查和审查） | `--agent antigravity --model gemini-4-hydrogen` |

## 不能碰的东西

- **真实硬件**：Agent 不运行硬件模式（不带 `--simulation` 的启动、`run_windows.bat`、NI/放大器/相机/SICM 连接）。真机验证只由用户在实验室 Windows 电脑上按 [docs/HARDWARE_VALIDATION.md](docs/HARDWARE_VALIDATION.md) 进行。
- **实验数据**：不读取、移动、改写或删除 `~/LDA-Data`（仿真数据 `~/LDA-Data/Simulated` 除外）及任何真实实验目录；测试只用临时目录和 `tests/fixtures/` 里的合成数据。不提交 `*.tdms`、实验报告、显微图像或其他真实输出。
- **本机设置**：不改 `~/Library/Application Support/LDA`（Windows 为 `%APPDATA%\LDA`）。
- **私有材料**：`legacy/private/`、`tools/npa_report/` 等 `.gitignore` 中的私有目录，文件和内容不提交进公开仓库，代码不在运行时读取它们。仓库是公开的。新增提及由测试拦截（现有几处在测试白名单里）。

## 改动要求

- 改了程序行为就按 [docs/VERSIONING.md](docs/VERSIONING.md) 升版本号（`lda/__init__.py`、`pyproject.toml`、`CHANGELOG.md` 三处一致），CHANGELOG 写明“验证”段：实际跑了什么、在哪个平台、哪些未在真机验证。只改文档或开发工具不升版本。打标签和发布由 Project Manager 在用户确认后执行。
- 改 TDMS 字段、通道、日志或报告结构时，同步 [docs/DATA_FORMAT.md](docs/DATA_FORMAT.md) / [docs/EXPERIMENT_REPORT_1.0.md](docs/EXPERIMENT_REPORT_1.0.md)，并向 Project Manager 说明——这些是跨项目共享格式。
- 设计约束见 [docs/DESIGN_SPEC.md](docs/DESIGN_SPEC.md)；界面布局见 [docs/UI_DESIGN_SPEC.md](docs/UI_DESIGN_SPEC.md)。
- 不新增或升级依赖，除非任务明确授权；授权后同时更新 `requirements.txt` 与 `requirements-lock.txt`。
- 不推送、不建外部 Issue/PR、不打标签，除非任务明确授权。

## 交付

完成时报告：改动摘要、关键文件、测试命令与结果（通过/失败/未运行）、未在真机验证的项目、遗留问题。
