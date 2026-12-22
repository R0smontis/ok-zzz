# ok-zzz 开发与发布规范

[正式版下载](https://github.com/R0smontis/ok-zzz/releases/latest) · [全部版本](https://github.com/R0smontis/ok-zzz/releases) · [构建记录](https://github.com/R0smontis/ok-zzz/actions/workflows/build.yml) · [开发环境与打包](docs/technical-notes.md)

## 分支与提交

| 分支 | 用途 | 合入方式 |
| --- | --- | --- |
| `main` | 默认分支，正式版和维护改动 | 从验收通过的 `develop` 提升，紧急修复从 `main` 开始 |
| `develop` | 日常集成、测试版 | 功能和修复优先向这里提 PR，正式发布后合入 `main` 的改动 |
| `feat/主题`、`fix/主题`、`chore/主题` | 单项改动 | 合入后核对独有提交和本地文件，再清理短期分支 |
| `hotfix/主题` | 线上紧急修复 | 合入 `main` 后回合到 `develop`，保留开发中的版本号 |

源码仓库保护两个长期分支，禁止强推和删除。`v*` 标签禁止移动和删除。历史版本按标签检出。应用只从本仓库的 GitHub Releases 下载已公开的独立版。

提交标题用 `类型(模块): 中文摘要`，例如 `fix(daily): 避免登录后重复执行任务`。独立问题分开提交。PR 写清复现步骤、改动范围、验证结果和剩余风险。依赖变更同步锁文件，新增运行资源检查 `deploy/ok-zzz.spec` 的资源列表。日志、截图和配置去除账号与凭据。

## 验证与验收

- 使用 Python 3.12，先运行 `python -m pytest -q tests/相关文件.py` 覆盖改动和调用方。修复补复现用例，识别改动对照正负样本，性能结论注明输入、基线和测量方式。
- 两个长期分支、PR 和手动运行执行 Windows 离线测试。发版标签还会触发发布。区分离线、回放与实机结果，消耗体力或道具前先取得授权。
- 正式版汇总自上个正式版以来的改动。检查启动、更新和受影响的核心任务，记录未覆盖场景。测试版发现阻塞问题时修复并递增测试序号。

## 准备版本

`X.Y.Z` 分别表示主版本、功能版本和修复版本。测试版从 `vX.Y.Z-beta.1` 开始递增，正式版用 `vX.Y.Z`。测试版必须高于已同步的测试版和正式版。正式版须高于已有正式版，可在更高版本的测试期间发布热修复。

1. 测试版在 `develop` 准备。转正式版时从已验收的提交准备发布改动，去掉测试后缀，新增正式版说明，合入 `main`。保留原测试标签。
2. 同步 `src/config.py` 与 `pyproject.toml` 的版本号，均不带 `v`。新增 `docs/releases/<标签>.md`，首行形如 `## v1.2.3 修复日常任务重复执行`，正文用中文写明用户可见变化、升级注意事项和已知问题。测试版标明基线和适用范围。Release 标题自动生成为 `版本号 — 中文摘要`。
3. 提交并推送目标分支，确认 CI 通过。从干净工作树执行以下 PowerShell 命令。一次推送一个标签，等待发布完成再推进该分支。手动运行只验证。

```powershell
$tag = Read-Host '本次完整标签'
git fetch origin --tags
if ($LASTEXITCODE -ne 0) { throw '获取远端失败' }
if (git status --porcelain) { throw '工作树有未提交文件' }
python tools/check_release.py $tag --publish
if ($LASTEXITCODE -ne 0) { throw '发布检查失败' }
git tag -a $tag -m $tag
if ($LASTEXITCODE -ne 0) { throw '创建标签失败' }
git push origin "refs/tags/$tag"
```

## 发布与恢复

1. 标签触发元数据、离线测试及 Windows 桌面构建。正式版和测试版共用发布队列。打包和发布前都核对远端分支、标签提交和版本顺序。
2. 工作流使用 PyInstaller 和 NSIS 生成独立安装包与更新 ZIP，执行离线自检并生成 `win32_sha256.txt`。测试版标为 Pre-release，正式版设为 Latest。
3. 核对源码标签、Release 通道和三个附件。在 Git Bash 运行 `sha256sum -c win32_sha256.txt`。在隔离目录验证安装、启动、应用内更新和覆盖修复。
4. 构建失败后可重跑失败任务。上传中断时先核对草稿及附件，再完成发布。已有更高版本时不要重新发布旧版覆盖 Latest。
5. 有问题的版本在发布页标明影响。可在「关于」关闭自动更新，手动选择上个有独立包的版本。维护者修复后发布更高版本，保留历史标签。
