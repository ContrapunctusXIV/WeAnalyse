# Windows 便携版发布指南

## 用户：解压即用

发布物为 `WeAnalyse-<version>-windows-x64.zip`，面向 **Windows 10/11 x64**，无需安装 Python。

1. 完整解压 ZIP，保留整个 `WeAnalyse/` 目录。
2. 双击 `WeAnalyse.exe`，默认启动本地工作台；保持命令行窗口打开。
3. 命令行参数仍然可用，例如 `WeAnalyse.exe doctor`、`WeAnalyse.exe demo` 和 `WeAnalyse.exe report ...`。
4. 使用同目录的 `.sha256` 文件核对下载完整性。

便携版不会向 `%APPDATA%` 写入聊天分析结果；输出仍写在用户指定路径或当前工作目录。直接读取微信 4.x 时，第三方组件可能在本机创建解密缓存和密钥缓存，具体边界见数据源文档。

## 维护者：本地构建

在 Windows x64、Python 3.13 环境中执行：

```powershell
scripts\build_release.ps1
```

脚本创建隔离的 `.venv-release`，安装 `.[wechat4]` 与 PyInstaller，构建 `dist/WeAnalyse/`，运行冻结版 `--version`、IM 阅读器资源检查和 Demo 冒烟测试，最后生成 ZIP 与 SHA-256。已有环境也可手动执行：

```powershell
python -m pip install -e ".[dev,wechat4]" -r packaging\requirements-release.txt
python scripts\build_release.py
```

调试构建问题时，可加 `--skip-smoke` 或 `--skip-zip`；发布产物不得跳过冒烟测试。

## 发布内容

- `WeAnalyse.exe`：无参数时启动工作台，有参数时调用原 CLI。
- Python、jieba、报告资源、工作台资源、ECharts、微信 4.x 可选直读依赖及原生 DLL。
- Datasette 0.65.7 与 Uvicorn：承载轻量 IM 阅读器及兼容的 JSON / 行页面；只绑定回环地址，不挂目录或任意 SQL。
- `START_HERE.txt`、`README.md`、`data-sources.md`、`third-party.md`。
- `LICENSE`、`licenses/`、`THIRD_PARTY_NOTICES.txt`、`build-info.json`。

采用 **onedir** 而非 onefile：避免每次启动解压大量原生库，便于验证依赖与杀毒软件排查。不要只分发 EXE。

## GitHub Actions

`.github/workflows/release.yml` 在推送 `v*` 标签或手动触发时运行测试并构建便携 ZIP。标签构建会创建同名 GitHub Release，上传便携 ZIP、源码包及各自的 `.sha256`；手动触发只上传 `WeAnalyse-windows-x64` Artifact。

## 签名与 SmartScreen

默认构建**不签名**。SmartScreen 的“未知发布者”不等于恶意软件，但会提高用户顾虑。正式发布建议为 EV/OV 代码签名证书增加签名步骤，并对签名后的 EXE 再跑一次完整冒烟测试。不要自签后声称已获得公开信任。

## 发布前检查

- `python -m pytest` 与 `ruff check src tests` 全部通过。
- 冻结版 Demo 能生成离线报告，中文路径输入/输出正常。
- 冻结版能打开导入消息库，`text__contains=今天` 返回正确结果，单行页面可打开，关闭后临时 SQLite 可删除。
- 若发布包含微信 4.x 直读，至少在一台已登录微信 4.x 的 Windows 机器上执行一次小日期窗口 `inspect --json`。
- 在不含源码、不含 Python 的干净 Windows VM 中验证启动、ZIP/JSON 导入和报告生成。
- 确认 ZIP 不包含 `outputs/`、真实聊天、密钥缓存、日志、测试数据或个人路径。
