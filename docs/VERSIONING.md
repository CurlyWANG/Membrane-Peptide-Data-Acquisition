# 版本管理与更新流程

本文说明 LDA 的版本号怎么定、代码怎么保存、怎样发布新版本、怎样回到旧版本，以及怎样把程序更新到实验室电脑。每个版本具体改了什么，见 [CHANGELOG.md](../CHANGELOG.md)。

## 1. 版本号规则

LDA 的前三代由 LabVIEW 开发。第四代采用 Python 和 Qt，首个正式版为 **LDA 4.0**，代码、安装包和采集记录统一使用版本号 `4.0.0`。此前的 `1.0.0-alpha.*` 属于这次重写的开发版本，已有标签和数据中的版本号继续用于追溯。

正式版使用 `主版本.次版本.修订号`。需要预发布时才附加阶段，例如 `4.1.0-beta.1`。

| 阶段 | 含义 | 能否用于正式实验 |
|---|---|---|
| `alpha` | 功能开发中，预发布，可有仿真或局部真机验证，不代表完整硬件验收 | 不能 |
| `beta` | 已通过 [HARDWARE_VALIDATION.md](HARDWARE_VALIDATION.md) 的全部真实硬件验收 | 可以小范围使用，同时用其他方式核对结果 |
| `rc` | 候选正式版，只修 bug，不加功能 | 可以 |
| 无后缀（如 `4.0.0`） | 正式版 | 可以 |

正式版之后：
- 修复问题或微调界面，修订号加 1，例如 `4.0.1`；
- 增加功能但兼容旧数据和旧配置，次版本加 1，例如 `4.1.0`；
- 数据格式或配置文件不再兼容，主版本加 1，例如 `5.0.0`。

两条硬规定：
1. **只要改了程序的行为，就必须换新版本号。** 只改文档可以不换。
2. **一个版本号只对应一份代码。** 每次发布都打 git 标签，标签发布后不再移动。

## 2. 版本号写在哪里

| 位置 | 写法 | 作用 |
|---|---|---|
| `lda/__init__.py` | `__version__ = "4.0.0"` | 程序内部使用，写入数据文件 |
| `pyproject.toml` | `version = "4.0.0"` | Python 标准写法，与上一行是同一个版本 |
| `CHANGELOG.md` | `## [4.0.0] — 2026-12-04` | 这一版的修改说明 |
| git 标签 | `v4.0.0` | 固定这一版的代码 |

`tests/test_version.py` 会检查前三处是否一致。有任何一处忘改，测试就会失败。

## 3. 从数据文件找回代码

从 1.0.0-alpha.5 开始，每个 TDMS 文件的根属性都写有：

| 属性 | 例子 | 含义 |
|---|---|---|
| `app_version` | `1.0.0-alpha.5` | 版本号 |
| `app_commit` | `1a2b3c4d5e6f` | 记录时运行的代码提交号 |
| `app_commit_dirty` | `no` / `yes` / `unknown` | 记录时代码相对这个提交有没有未保存（未提交）的修改 |
| `app_commit_source` | `git checkout` / `downloaded archive` / `unknown` | 提交号从哪里读到的（alpha.6 起） |
| `app_describe` | `v1.0.0-alpha.5` | 例如 `v1.0.0-alpha.5-2-g1a2b3c4-dirty`，表示在该标签之后又有 2 次提交，且有未提交的修改 |

查看方法：Data → Details → Metadata 页。程序的 Help → About 和窗口标题也显示当前的版本号和提交号。

根据 `app_commit` 找回当时的代码：

```
git --no-pager show --stat 1a2b3c4d5e6f          # 看这次提交改了什么
git switch --detach 1a2b3c4d5e6f      # 切换到这份代码（看完用 git switch main 回来）
```

如果 `app_commit_dirty` 是 `yes`，说明记录时代码有未提交的修改，无法从仓库精确复原。**正式实验前，先把修改提交并发布版本。**

## 4. 哪些内容在仓库里

| 纳入版本管理 | 不纳入（见 `.gitignore`） |
|---|---|
| 源代码 `lda/`、`main.py` | `.venv/`（Python 环境，每台电脑各自生成） |
| 测试 `tests/` | 缓存 `__pycache__/`、`.pytest_cache/` |
| 文档 `README.md`、`CHANGELOG.md`、`docs/` | 实验数据 `*.tdms` |
| 示例协议和硬件配置 `examples/` | 本地备份 `.backup-*.tar.gz` |
| 启动脚本、依赖清单 | |

以下内容不在程序文件夹里，更新或回退程序都不会影响它们：
- **实验数据：** Settings 里设置的数据文件夹，默认 `~/LDA-Data`（模拟数据在 `~/LDA-Data/Simulated`）。
- **个人设置、当前硬件配置、协议库、日志：**
  - Mac：`~/Library/Application Support/LDA`
  - Windows：`%APPDATA%\LDA`
  - 从开发版升级时自动沿用已有的 `LDA Studio` 配置目录。Help → About 可查看实际路径。

自 4.2.0-alpha.18 起，备份位置使用独立的新设置。回退期间改过备份位置的，升级后请在 **Settings → Export** 重新核对。

> 协议库在设置文件夹中，不随代码一起管理。要保存一个协议的版本，请用 Protocol Library 的 Export 导出备份。

## 5. 常用 git 命令

在程序文件夹里打开终端（Mac 用"终端"，Windows 用 PowerShell 或 Git Bash）：

| 想做的事 | 命令 |
|---|---|
| 看当前状态（有没有未提交的修改） | `git status` |
| 看版本历史 | `git --no-pager log --oneline --decorate -20` |
| 看所有发布版本 | `git tag -l` |
| 比较两个版本改了哪些文件 | `git --no-pager diff --stat v1.0.0-alpha.4 v1.0.0-alpha.5` |
| 看某个版本的详细修改 | `git --no-pager show v1.0.0-alpha.5` |
| 临时切换到旧版本运行 | `git switch --detach v1.0.0-alpha.4` |
| 回到最新版本 | `git switch main` |
| 放弃某个文件尚未提交的修改（会丢失这些修改） | `git restore 文件路径` |

## 6. 发布新版本的步骤

以发布 `4.0.0` 为例：

1. 修改代码，运行测试：
   - Mac：`.venv/bin/python -m pytest`
   - Windows：`.venv\Scripts\python -m pytest`
2. 修改版本号：`lda/__init__.py` 改为 `4.0.0`，`pyproject.toml` 改为 `4.0.0`。
3. 在 `CHANGELOG.md` 中，把"[未发布]"下的内容移到新标题 `## [4.0.0] — 日期` 下。每个版本写清楚：
   - 新增
   - 修正
   - 改变的行为（升级注意）
   - 验证情况：实际测试过什么、在哪台电脑上、真实硬件还是模拟
4. 再运行一次测试，确认 `test_version` 通过。
5. 提交并打标签：

   ```
   git add -- <已审核的文件路径>
   git --no-pager diff --cached --stat
   git commit -m "4.0.0：一句话说明这一版做了什么"
   git tag -a v4.0.0 -m "LDA 4.0.0"
   ```

6. 上传到 GitHub（包括标签）：`git push --follow-tags`

## 7. 在实验室 Windows 电脑上安装和更新程序

代码保存在 GitHub 公开仓库 `CurlyWANG/Membrane-Peptide-Data-Acquisition` 中：https://github.com/CurlyWANG/Membrane-Peptide-Data-Acquisition 。仓库是公开的，下载和更新都**不需要登录 GitHub**。以下三种方式任选其一。

**方式 A：git clone（推荐）**
优点：更新只需一条命令，程序能检测本地有没有改动。
1. 安装 Git for Windows：https://git-scm.com/download/win （安装选项保持默认即可）。
2. 在要放程序的位置打开 PowerShell，运行：

   ```
   git clone https://github.com/CurlyWANG/Membrane-Peptide-Data-Acquisition.git LDA
   ```

   最后的 `LDA` 是本地文件夹名，可以换成别的名字。
3. 进入 `LDA` 文件夹，双击 `run_windows.bat`。第一次运行会创建 `.venv` 并安装依赖，需要联网，耗时几分钟。
4. 以后更新：确认工作树无待保留的修改后，在程序文件夹里运行 `git pull --ff-only`，然后启动程序。
   - 要使用某个指定版本：`git switch --detach v4.0.0`；
   - 回到最新版本：`git switch main`。

**方式 B：下载 ZIP（不需要安装 git）**
1. 用浏览器打开仓库页面（不需要登录）。
2. 下载：
   - 最新版本：点绿色的 **Code** 按钮 → **Download ZIP**；
   - 指定版本：点 **Tags**，选择版本，再下载 ZIP。
3. 解压到**一个新文件夹**，不要覆盖旧版本。解压出的文件夹名类似 `Membrane-Peptide-Data-Acquisition-main`，可以改名，例如 `LDA-4.0.0`。然后双击 `run_windows.bat`。
4. 从 alpha.6 起，程序能从 ZIP 中读出提交号，数据文件照常记录；`app_commit_dirty` 显示 `unknown`。

**方式 C：U 盘拷贝**
- 拷贝整个程序文件夹，**包括隐藏的 `.git` 文件夹，不要拷 `.venv`**；在 Windows 上放进一个新文件夹，然后双击 `run_windows.bat`。

无论用哪种方式，启动后都打开 Help → About，确认版本号和提交号与预期一致。

**注意事项**
- 实验室电脑只下载、不上传，所以不要在上面登录 GitHub，也不要保存 GitHub 账号或 token。修改代码和上传只在你自己的电脑上做。
- 仓库是公开的，任何人都能看到代码、文档和提交记录，包括提交者的名字和邮箱。不要把实验数据、密码或含个人信息的文件提交进仓库。实验数据（`*.tdms`）已在 `.gitignore` 中排除。

## 8. 实验室测试后的反馈

出现问题时，请记录以下内容：
- 版本号和提交号（Help → About）；
- 操作步骤和错误提示原文；
- 日志文件（Side panels → Open log folder）；
- 相关的 TDMS 文件（文件里已写有版本信息）。

修复后会发布新版本，并在 CHANGELOG 中说明修复了哪个问题、怎样验证的。

## 9. 历史说明

- git 仓库建立于 1.0.0-alpha.5。其中 alpha.3 和 alpha.4 两个提交是按当时安装在 Mac 上的代码补录的：
  - alpha.3 来自安装 alpha.4 前做的备份；
  - alpha.4 是经过测试的安装版本。
  
  两者的提交时间是补录的时间，版本的实际日期以 CHANGELOG 为准。
- alpha.1 和 alpha.2 的源代码没有保存，只有 CHANGELOG 中的文字记录。
- alpha.5 之前录制的文件没有 `app_commit` 属性，只能通过 `app_version` 对应版本。
- 2026-12-02（alpha.6 发布后）起，代码同步保存在 GitHub 公开仓库 `CurlyWANG/Membrane-Peptide-Data-Acquisition` 中，包括全部版本标签。
  - 建仓库时 GitHub 自动生成了一个只有两行 README 的初始提交。这个提交已合并进 `main`，没有删除；合并时保留本项目的 README。
