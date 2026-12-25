<div align="center">

# WeAnalyse

### 微信聊天记录的本地筛选、统计与离线报告

**过滤广告群 · 选择时间与章节 · 本地分析 · 单文件离线报告**

[![Version](https://img.shields.io/badge/version-2.2.0-147c6b)](https://github.com/ContrapunctusXIV/WeAnalyse/releases)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![WeChat](https://img.shields.io/badge/WeChat-4.x%20%2F%20导出文件-07C160?logo=wechat&logoColor=white)](#compatibility)
[![License](https://img.shields.io/badge/license-MITNC--1.0-e26d52)](LICENSE)
[![Local First](https://img.shields.io/badge/local--first-100%25-172b2a)](#privacy)

<img src="examples/screenshots/final/demo-hero.png" alt="WeAnalyse 使用完全虚构数据生成的年度报告封面" width="100%">

<sub>上图由 <code>weanalyse demo</code> 生成。所有人物、群名与消息均为虚构，不含真实聊天数据。</sub>

**[快速开始](#quick-start) · [Demo 截图](#demo) · [微信版本](#compatibility) · [可视化筛选](#workbench) · [隐私边界](#privacy) · [使用与数据源文档](docs/data-sources.md)**

</div>

---

## 时间、会话与内容统计，汇集为一份离线报告

WeAnalyse 读取你**本人合法持有**的微信聊天记录，在本机完成筛选、统计与可视化，最后交付一个可直接双击、可打印为 PDF 的 HTML 文件。

无需上传聊天、无需登录第三方账号、无需部署服务器。报告内联 CSS、JavaScript、数据与 Apache ECharts，断网也能打开。

| 能力 | 你可以做什么 |
| --- | --- |
| **广告群筛选** | 查看疑似营销会话及命中原因，逐个确认或一键取消勾选；不修改原始数据 |
| **组合过滤** | 按会话、好友 / 群聊 / 公众号、消息类型、收发方向自由组合 |
| **时间窗口** | 只分析某一年、某个月或任意日期区间，支持 IANA 时区 |
| **工作区恢复** | 自动保存本机标准化 SQLite 快照，重启后恢复消息、筛选和报告参数，无需重扫原路径 |
| **章节定制** | 独立选择封面、高光、总览、时间、关系、内容、方法与隐私 |
| **可解释统计** | 月度趋势、日历热力、24 小时节奏、最长连续聊天的人、群内发言人、热词与表情 |
| **本地处理** | 仅监听本机回环地址，无遥测；可选匿名化联系人、群名与发言人 |
| **离线单文件** | 不依赖 CDN；一个 HTML 就能阅读、归档、打印，适配桌面与手机 |
| **消息阅读器** | 轻量双栏 IM 聊天界面，按时间阅读气泡、搜索消息与切换会话；正文只保存在本机 SQLite，v2 索引支持本地图片解密、语音 WAV 与 MP4 按需播放 |
| **五种数据源** | 微信 4.x 本机库、WDA JSON、WeChatMsg / MemoTrace CSV、旧 iOS、WIF |

<a id="demo"></a>
## Demo：使用合成数据预览报告

以下截图全部来自同一份**确定性合成数据**。`林夏`、`大学室友群` 等名称均为虚构，仅用于演示排版与统计结果。

<div align="center">
  <img src="examples/screenshots/final/demo-overview.png" alt="合成 Demo 的总览指标与月度趋势" width="49%">
  <img src="examples/screenshots/final/demo-content.png" alt="合成 Demo 的消息类型与内容分析" width="49%">
  <br>
  <sub>总览与月度节奏</sub> · <sub>消息类型与内容档案</sub>
</div>

<details>
<summary>查看更多：高光、时间、关系、方法与移动端</summary>

- [统计高光](examples/screenshots/final/demo-highlights.png)
- [时间节奏](examples/screenshots/final/demo-time.png)
- [人物与群聊](examples/screenshots/final/demo-relations.png)
- [方法与隐私](examples/screenshots/final/demo-method.png)
- [移动端](examples/screenshots/final/demo-mobile.png)
- [完整长图与更多截图](examples/screenshots/final/)

</details>

在本地生成 Demo：

```powershell
python -m pip install -e .
python -m weanalyse demo --open
```

命令只创建虚构的 `demo-data/` 和 `demo-report.html`，**不会读取微信目录，也不需要任何真实聊天记录**。

<a id="quick-start"></a>
## 快速开始

### 1. 准备环境

- Python **3.11 或更高版本**。
- Windows 用户可直接双击 BAT；命令行在 Windows、macOS、Linux 均可使用。
- 只有“直接读取 Windows 微信 4.x 数据库”需要 Windows 10/11、64 位 Python 和可选依赖；导入文件不受此限制。

```powershell
git clone https://github.com/ContrapunctusXIV/WeAnalyse.git
cd WeAnalyse
python -m pip install -e ".[reader]"
```

> 如果系统同时安装了多个 Python，请始终使用同一个解释器执行 `python -m pip` 与 `python -m weanalyse`。

### 2. 打开可视化工作台

**Windows：双击 `ui.bat` 或 `run.bat`。** 两个文件都会直接打开工作台；BAT 会自动定位项目目录与可用的 Python。

也可以使用命令行：

```powershell
python -m weanalyse ui
```

默认地址为 `http://127.0.0.1:8765`。端口被占用时，让系统自动选择空闲端口：

```powershell
python -m weanalyse ui --port 0
```

### 3. 导入、筛选、生成

1. **导入**：选择 ZIP / JSON / CSV / SQLite，或粘贴导出目录、微信 4.x 数据目录；可先限定日期。
2. **筛选**：勾选想保留的会话，设置消息类型与收发方向；疑似营销会话只会提示，不会自动排除。
3. **生成**：核对实际保留条数，选择报告章节、标题、榜单、热词与匿名化，然后生成 HTML。

<a id="release"></a>
## Windows 便携版

不想安装 Python 的 Windows 10/11 x64 用户，可以从 [GitHub Releases](https://github.com/ContrapunctusXIV/WeAnalyse/releases) 下载 `WeAnalyse-<版本>-windows-x64.zip`。完整解压后双击 `WeAnalyse.exe` 即可启动工作台，CLI、报告资源和微信 4.x 可选直读依赖均随包提供。

本地构建与签名、CI 发布、验收清单见 **[便携版发布指南](docs/release.md)**。默认构建不做代码签名，分发时请同时提供 SHA-256。

<a id="workbench"></a>
## 可视化筛选与疑似营销提示

<img src="examples/screenshots/workbench/import.png" alt="WeAnalyse 本地工作台导入页，空状态且不含聊天数据" width="100%">

<sub>工作台导入页空状态。页面不预置任何账号、联系人或本机聊天路径。</sub>

工作台提供三类筛选，所有统计都会在筛选后重新计算：

| 层级 | 可选项 |
| --- | --- |
| **会话级** | 搜索、按消息量 / 最近活跃 / 名称排序、分页、逐个勾选、批量处理筛选结果 |
| **会话类型** | 好友、群聊、公众号、未知 |
| **消息级** | 文字、图片、语音、视频、表情、链接、文件、小程序等 16 种类型；发出 / 收到 / 方向未知 |

疑似营销判断综合名称关键词、营销正文、链接 / 小程序占比等信号，并显示中文原因。它是**人工筛选建议**，不是内容审查，也不会修改原始导出。

生成前可查看保留率与排除条数；“方法与隐私”章节也会记录筛选前后的数量，便于复核。

<a id="compatibility"></a>
## 微信版本与数据源

**微信小版本与导出文件格式是两件事。** 文件适配器只关心文件结构；`wechat4` 直读还取决于第三方读取组件是否支持当前微信小版本。

| 你的微信 / 数据 | 推荐入口 | 支持情况与注意事项 |
| --- | --- | --- |
| **Windows 微信 4.x，已登录本人账号** | `wechat4` 直读 `xwechat_files / db_storage` | 推荐，无需先导出；需可选依赖。微信升级后若读取器暂不兼容，请改用 JSON |
| **Windows / macOS 微信 4.x** | WeChatDataAnalysis 导出 **JSON / ZIP** | 最通用的文件路线；ZIP 可直接导入，无需解压 |
| **微信 3.x 或导出工具支持的其他版本** | WeChatMsg / MemoTrace 导出 **CSV** | 支持新旧列名；能否取得导出取决于第三方工具，不是 WeAnalyse 对原库直读的承诺 |
| **2019 年前后的旧 iOS 备份** | `MM.sqlite` + 可选 `WCDB_Contact.sqlite` | 仅支持旧 `Chat_<32hex>` 表结构；不是现代 iOS 备份获取方案 |
| **希望留档、匿名或二次分析** | WeAnalyse **WIF** | 与微信版本无关；由 `weanalyse export` 生成 |

> **当前边界**：不直接连接手机，不直接解析现代 iOS 备份，不承诺兼容每一个微信小版本，也不提供绕过账号验证或访问他人设备的能力。

### 路线 A：Windows 微信 4.x 直读

```powershell
# 只有这条路线需要额外安装只读组件
python -m pip install -e ".[wechat4]"

# 推荐先用较窄日期窗口确认环境与数据范围
python -m weanalyse inspect "D:\path\to\xwechat_files" --from 2025-01-01 --to 2025-12-31
python -m weanalyse report "D:\path\to\xwechat_files" --from 2025-01-01 --to 2025-12-31 --open
```

路径可以是 `xwechat_files` 根、账号目录或 `db_storage`。多账号环境建议明确选择账号目录。

`wechat4` 会把日期条件下推到 SQL，避免为了短期报告先加载全部历史。密钥读取与解密由显式安装的 `wechatauto-replica` 完成；WeAnalyse 本身不分发解密算法、不读取微信进程内存、不写回原库。

### 路线 B：JSON / ZIP（最通用）

在 WeChatDataAnalysis 中导出 JSON，然后直接选择 ZIP，或在工作台粘贴包含多个 JSON 的目录：

```powershell
python -m weanalyse report "D:\path\to\export.zip" --from 2025-01-01 --to 2025-12-31 --open
```

### 路线 C：CSV

```powershell
python -m weanalyse report "D:\path\to\csv-export" --format wechatmsg-csv --open
```

新版中文导出若缺少 `IsSender`，方向推断结果会写入数据提示；不确定时优先使用能明确记录收发方向的 JSON。

### 路线 D：旧 iOS / WIF

```powershell
python -m weanalyse report "D:\path\to\old-ios" --format legacy-ios --open
python -m weanalyse export "D:\path\to\export.zip" --out "D:\path\to\wif" --anonymize
python -m weanalyse report "D:\path\to\wif" --open
```

完整的导出步骤、Backup 目录说明与排错见 **[数据源指南](docs/data-sources.md)**。

## 报告章节

| 章节 | 内容 |
| --- | --- |
| **封面 / 高光** | 时间窗口、关键数字、消息最多的一天与时段、最长连续聊天的人、最长连续活跃、高频词与常用表情 |
| **01 总览** | 消息、收发、活跃天数、文字、深夜与非文字指标，月度和逐年趋势 |
| **02 时间** | 日历热力、星期 × 小时、24 小时、一周节奏、连续活跃 |
| **03 关系** | Top 联系人、Top 群聊、主要群聊发言人、单聊会话段与可见响应间隔；只描述消息数据，不评价关系好坏 |
| **04 内容** | 消息类型、热词词云、方括号表情与表情包 |
| **05 方法与隐私** | 统计口径、筛选记录、数据来源、质量提示与匿名化状态 |

报告支持章节导航、阅读进度、响应式布局、减少动态效果偏好，以及打印 / PDF。

## CLI 速查

```text
python -m weanalyse ui       [--port 8765] [--no-open] [--quiet]
python -m weanalyse demo     [--seed N] [--open] [--no-report]
python -m weanalyse inspect  SOURCE [--from DATE] [--to DATE] [--json]
python -m weanalyse report   SOURCE [--from DATE] [--to DATE] [--out FILE]
                             [--format auto] [--anonymize] [--save-json FILE] [--open]
python -m weanalyse export   SOURCE --out DIR [--anonymize]
python -m weanalyse doctor
```

- 日期格式为 `YYYY-MM-DD`，含开始与结束当天，默认时区 `Asia/Shanghai`。
- `--format`：`auto / wechat4 / wda-json / wechatmsg-csv / legacy-ios / weanalyse`。
- `--top N` 控制联系人与群聊榜单；`--max-words N` 控制热词数量。
- Windows 下 `run.bat <相同参数>` 等价于 `python -m weanalyse <相同参数>`；不带参数则打开 UI。
- 完整参数以 `python -m weanalyse <命令> --help` 为准。

<a id="privacy"></a>
## 隐私与分享前检查

- **本地处理**：工作台只绑定 `127.0.0.1`，变更接口需要每次启动生成的随机令牌，不向第三方服务上传聊天。
- **只读分析**：不修改微信消息、不发送消息、不下载媒体；临时导入文件在正常关闭工作台时清理。
- **工作区缓存**：通过工作台导入时会保留本机 SQLite 快照，以便下次直接恢复；它包含聊天正文，应与原始导出同等保管，可在界面中一键清除，不会删除原始数据或已生成报告。
- **匿名化可选**：`--anonymize` 或界面中的匿名化开关会稳定替换联系人、群名和发言人。
- **匿名化不是万能脱敏**：它不会自动识别正文里的手机号、地址、证件号、照片或其他可识别信息，也可能改变热词与文字长度统计。公开分享前务必人工检查整份报告。
- **不要提交真实数据**：`outputs/`、`demo-data/` 与 `demo-report.html` 已加入 `.gitignore`；自己的 ZIP、CSV、SQLite、WIF 和真实报告也不要上传到 Issue 或 Pull Request。
- **合法持有**：只分析本人账号或已取得明确授权的数据。聊天记录也包含他人的个人信息。
- **描述而非推断**：不做情绪、人格、心理或关系健康度判断。

更多技术边界见 [隐私与数据源说明](docs/data-sources.md) 和 [第三方许可](docs/third-party.md)。
消息阅读器的架构、查询语法、生命周期和开源选型见 **[本地聊天记录阅读器](docs/reader.md)**。

本地图片、语音、视频的可用范围、私有媒体索引和开源许可证说明见 **[本地媒体浏览与开源组件](docs/media.md)**。旧 v1 归档仍可阅读，但需要重新导入或补建索引才能启用媒体预览。
工作区恢复和缓存位置见 **[持久工作区](docs/workspace.md)**。

## 常见问题

<details>
<summary><strong>双击 BAT 没有打开怎么办？</strong></summary>

确认已安装 Python 3.11+，并在项目目录执行过 `python -m pip install -e .`。新版 BAT 会定位到脚本所在目录、优先使用命令行可用的 Python，失败时保留窗口显示原因。也可运行 `python -m weanalyse doctor` 排查环境。

</details>

<details>
<summary><strong>微信升级后 wechat4 读不了怎么办？</strong></summary>

第三方读取组件可能需要适配新的小版本。不要修改或降级自己的重要数据；改用 WeChatDataAnalysis 导出的 JSON / ZIP，其余分析与报告功能不受影响。

</details>

<details>
<summary><strong>疑似营销群会被自动删除吗？</strong></summary>

不会。原始数据始终不变，疑似标记只是建议。只有你取消勾选或点击“排除疑似营销”后，当前报告的输入才会变化，并且可以随时重新勾选。

</details>

<details>
<summary><strong>为什么开启匿名化后热词略有变化？</strong></summary>

匿名化会同步替换正文中的已知名字，因此文字长度与分词结果可能变化；消息总量、时间和结构性关系统计不变。

</details>

## 技术与项目结构

```text
src/weanalyse/
├─ models.py             统一消息模型、日期与时区
├─ sources/              5 种数据源适配器
├─ selection.py          会话清单、营销提示与组合筛选
├─ analytics.py          单遍统计与 AnalyticsPayload
├─ anonymize.py          稳定匿名化
├─ report/               离线 HTML、图表与可选章节渲染
├─ webapp.py + web/      标准库本地服务与无构建前端
├─ demo.py               确定性的虚构演示数据
└─ cli.py                ui / demo / inspect / report / export / doctor
```

运行期核心依赖只有 `jieba` 与 Python 标准库；报告图表使用本地内联的 Apache ECharts。前端不需要 Node.js 或 npm 构建。

```powershell
# 开发环境
python -m pip install -e ".[dev,browser,reader]"
python -m pytest
python -m ruff check src tests
python -m weanalyse demo --quiet
```

测试使用合成数据与临时目录。更多设计决策见 [架构](docs/architecture.md)、[数据契约](docs/CONTRACT.md)、[QA 记录](docs/qa-report.md)、[从 1.0 迁移](docs/migration.md) 和 [更新日志](CHANGELOG.md)。

## 贡献与反馈

欢迎提交 Issue 和 Pull Request：

- 描述问题时附上**微信大版本、数据源格式、WeAnalyse 版本与错误文本**，不要附真实聊天文件。
- 新解析器请提供最小、虚构的结构样本；不要把个人数据库或导出 ZIP 上传到 GitHub。
- 功能修改请包含相应测试与文档，保持本地优先和只读边界。

项目地址：[github.com/ContrapunctusXIV/WeAnalyse](https://github.com/ContrapunctusXIV/WeAnalyse)。

## 致谢与许可

- **MIT + NO CLAUDE License（MITNC-1.0）**，详见 [LICENSE](LICENSE)。这是 source-available 自定义许可，不是 OSI 标准 MIT；商业使用并不被一概禁止，Anthropic/Claude 等排除方及保留权利以许可证全文为准。
- 图表：**Apache ECharts**，Apache-2.0；中文分词：**jieba**，MIT。
- 数据获取与研究参考：WeChatDataAnalysis、WeChatMsg / MemoTrace 等社区项目，详见 [研究记录](docs/research.md) 与 [第三方许可](docs/third-party.md)。
- WeAnalyse 1.0（2019–2020）已归档至 [`archive/legacy-2019/`](archive/legacy-2019/README.md)；已经发布的历史版本及既有副本仍按原 GPLv3 许可，本次变更不追溯改变历史发布。

---

<div align="center"><sub>WeAnalyse · 本地处理 · 无遥测 · 仅做描述性统计</sub></div>
