# PyInstaller onedir build for Windows x64.  Invoke through scripts/build_release.py.
from PyInstaller.utils.hooks import collect_all, copy_metadata

datas = [
    ('../src/weanalyse/report/template.html', 'weanalyse/report'),
    ('../src/weanalyse/report/report.css', 'weanalyse/report'),
    ('../src/weanalyse/report/report.js', 'weanalyse/report'),
    ('../src/weanalyse/report/assets/echarts.min.js', 'weanalyse/report/assets'),
    ('../src/weanalyse/report/assets/THIRD_PARTY_NOTICES.txt', 'weanalyse/report/assets'),
    ('../src/weanalyse/web/index.html', 'weanalyse/web'),
    ('../src/weanalyse/web/app.css', 'weanalyse/web'),
    ('../src/weanalyse/web/app.js', 'weanalyse/web'),
    ('../src/weanalyse/web/reader.html', 'weanalyse/web'),
    ('../src/weanalyse/web/reader.css', 'weanalyse/web'),
    ('../src/weanalyse/web/reader.js', 'weanalyse/web'),
]
datas += copy_metadata('wechatauto-replica')
datas += copy_metadata('jieba')
binaries = []
hiddenimports = []

for package in ('jieba', 'wechatauto', 'tzdata', 'datasette', 'uvicorn'):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports
hiddenimports += ['win32crypt', 'zstandard', 'tzdata.zoneinfo']

a = Analysis(
    ['entrypoint.py'],
    pathex=['../src'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['pytest', 'playwright', 'PIL.ImageQt'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='WeAnalyse',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='WeAnalyse',
)
