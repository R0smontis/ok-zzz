# -*- mode: python ; coding: utf-8 -*-
"""ok-zzz PyInstaller 打包配置。

构建: .venv/Scripts/pyinstaller --noconfirm deploy/ok-zzz.spec
产物: dist/ok-zzz/ok-zzz.exe（onedir，含运行时与全部资产）

说明：
- 任务类经字符串动态导入（ok-script init_class_by_name），因此整包收集
  src/onedragon/zzz_od 子模块为 hiddenimports。
- onnxocr（ok-script[ocr]）在运行期按名导入，同样需要 hiddenimports。
- assets/config/i18n/icons 作为数据文件随包分发；config 中仅带模板与
  战斗/路线配置，不带用户运行时实例目录。
"""
import os
import sys
import shutil
from zipfile import ZipFile, ZipInfo
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(SPEC)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)  # 让 collect_submodules('src') 可导入
SRC_ROOT = os.path.join(ROOT, 'src')
if SRC_ROOT not in sys.path:
    sys.path.insert(0, SRC_ROOT)

# The port uses top-level imports. Collecting it under src.* as well
# embeds a second copy and lets modules acquire two sets of singletons.
_collected_src = collect_submodules('src', filter=lambda name: not name.startswith(('src.onedragon', 'src.zzz_od')))
print(f'[spec] collect_submodules(src) -> {len(_collected_src)} 个模块')
assert len(_collected_src) > 10, 'src 子模块收集失败'
hiddenimports = (
    _collected_src
    + collect_submodules('onedragon')
    + collect_submodules('zzz_od')
    + collect_submodules('onnxocr')
    # ok.gui redirects to ok.ui.qt and exposes the same files via __path__.
    + collect_submodules('ok', filter=lambda name: not name.startswith(('ok.test', 'ok.web', 'ok.gui.')))
    + ['onnxocr.onnx_paddleocr', 'vgamepad', 'win32timezone']
)

# Never distribute local accounts, saved routes or other untracked working files.
import subprocess
tracked = subprocess.check_output(
    ['git', 'ls-files', '-z', '--', 'config', 'assets', 'i18n', 'icons'], cwd=ROOT,
).decode('utf8').split('\0')
tracked = {name for name in tracked if name and (Path(ROOT) / name).is_file()}
# Templates are seeded in the user's work directory at startup. Store them
# together so NSIS and the updater only have to create one file.
templates = []
resources = []
for name in sorted(tracked):
    path = Path(ROOT) / name
    if name.startswith('assets/models/'):
        if path.suffix == '.zip' and all(path.with_name(f).relative_to(ROOT).as_posix() in tracked
                                         for f in ('model.onnx', 'labels.csv')):
            continue
    elif name.startswith(('assets/', 'config/')):
        templates.append(name)
        continue
    resources.append((str(path), os.path.dirname(name)))
# This x64 bundle uses the ViGEm client only. The optional driver has its
# own installation guide and is never installed by the application.
datas = [
    (os.path.join(ROOT, 'LICENSE'), '.'),
    (os.path.join(ROOT, 'THIRD_PARTY_NOTICES.md'), '.'),
    (os.path.join(ROOT, 'README.md'), '.'),
    (os.path.join(ROOT, 'docs/live-debug.md'), 'docs'),
    (os.path.join(ROOT, 'docs/character-templates-claret-roxy.md'), 'docs'),
] + resources + collect_data_files('vgamepad', excludes=['**/install/**', '**/x86/**']) \
    + collect_data_files('onnxocr') \
    + collect_data_files('ok')

a = Analysis(
    [os.path.join(ROOT, 'main.py')],
    pathex=[ROOT, SRC_ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'tests', 'tools', 'matplotlib', 'pytest', 'PIL.AvifImagePlugin', 'PIL._avif'],
    noarchive=False,
)
pyz = PYZ(a.pure)

# 一条龙配置/模板和 ok-script 图标、翻译均按 EXE 所在目录读取。
# DLL/第三方资源仍留在 _internal，项目资源独立放在程序根目录。
project_resources = []
runtime_datas = []
for item in a.datas:
    destination, source, kind = item
    first = destination.replace('\\', '/').split('/')[0]
    if first in ('assets', 'config', 'i18n', 'icons', 'docs',
                 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'README.md') \
            and os.path.commonpath([ROOT, os.path.abspath(source)]) == ROOT:
        project_resources.append(item)
    else:
        runtime_datas.append(item)
a.datas = runtime_datas
# Qt 使用 Windows 提供的无版本后缀 ICU API；构建主机 PATH 中的
# Poppler 也含同名 ICU，但导出符号不同，混入后会导致 Qt DLL 无法加载。
# Qt is only used for 2D widgets. Flutter ships its own renderer.
a.binaries = [item for item in a.binaries
              if os.path.basename(item[0]).lower() != 'opengl32sw.dll'
              and not (os.path.basename(item[0]).lower() == 'icuuc.dll'
                       and 'poppler' in item[1].lower())]

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='ok-zzz',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # GUI 子系统：启动时不创建黑色 CMD 窗口，诊断保留到日志文件。
    icon=os.path.join(ROOT, 'desktop/windows/runner/resources/app_icon.ico'),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='ok-zzz',
)
for destination, source, _kind in project_resources:
    target = Path(coll.name) / destination
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
# Use fixed timestamps and no inner compression. The outer installer / ZIP
# compresses adjacent templates together, including their repeated metadata.
from src.runtime.bundle import RESOURCES, verify_resources
with ZipFile(Path(coll.name) / RESOURCES, 'w') as archive:
    for name in templates:
        archive.writestr(ZipInfo(name), (Path(ROOT) / name).read_bytes())
verify_resources(Path(coll.name))
print(f'[spec] 已打包 {len(templates)} 个模板和 {len(project_resources)} 个独立资源')
