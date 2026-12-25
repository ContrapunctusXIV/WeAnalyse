# 更新日志（CHANGELOG）

本文件记录 WeAnalyse 的版本变化。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)；版本号遵循语义化版本。
1.0（2019–2020）的历史原文见 [`archive/legacy-2019/README-2019.md`](archive/legacy-2019/README-2019.md) 与 git 历史。

## [2.2.0] — 2026-12-25

### Added

- **Reader v2 本地媒体浏览**：图片按需定位与 `.dat` 解密、SILK 语音转 WAV、MP4 编码验证与兼容转码；支持 GET/HEAD、单段 Range、懒加载和不可用摘要。普通附件中的表情仅在能定位并验证图片时显示，WXGF、独立表情库和 CDN 补下载不在本版承诺范围内。
- **Workspace v2 媒体引用**：可选 `MediaRef` 随本机快照持久化，保留旧 v1 快照和 Reader v1 归档的只读兼容；匿名化会清除媒体定位引用。
- **私有媒体 sidecar**：Reader 主库仅保存随机 `media_ref`，原始账号、会话 ID、路径与消息定位参数放在不挂载到 Datasette 的独立 sidecar；媒体 URL 使用同源随机令牌。

### Changed

- 当前工作树改用 **MIT + NO CLAUDE License（MITNC-1.0）**；已经发布的历史版本及既有副本仍按原 GPLv3 许可，第三方组件保留各自许可。

### Fixed

- **归档并发与原子性**：串行化 sidecar 发布、主库替换和旧文件清理，避免并发写入或清理失败误删当前媒体索引。
- **完整历史日历**：不再把热力图截断到最近 1830 天，可按年访问完整报告范围。
- **阅读器浏览边界**：完善联系人滚动分页、非文本消息展示、深链和移动端布局；切换会话或搜索会取消旧媒体请求。
- **工作台恢复流程**：修复恢复后报告预览与生成按钮状态，保留已确认的筛选和报告参数。

## [2.1.0] — 2026-12-24

### Added

- **持久工作区**：本机 SQLite 快照跨重启恢复导入数据、筛选和报告参数，无需重新填写路径或扫描原始微信；支持显式清除缓存，演示数据不会覆盖真实工作区。
- **大型 MemoTrace 兼容**：CSV 表头与正文流式读取、日期下推，支持单个 `messages.csv` 中多个 `TalkerId` 的安全拆分。
- **最长连续聊天的人**：按好友分别计算本地自然日连续活跃段，报告展示联系人、起止日期、连续天数与段内消息数，并可跳转查看对应聊天；不要求双方当天都发言。
- **轻量 IM 消息阅读器**：默认表格页升级为双栏聊天界面，提供会话搜索、消息气泡、日期分隔、中文正文搜索、分页加载和移动端布局；保留 Datasette JSON / 行页面及报告深链兼容，无新增前端框架或远程资源。
- **对话片段统计**：全部会话按 6 小时间隔切段，展示段内消息量与首末观察跨度的中位数/P90、单消息片段和消息最多的片段；片段与联系人可直接跳转到本机消息阅读器。
- **关系与内容维度**：单聊增加片段结构和双向消息片段占比；群聊增加本人发言与最多 5 位已知发言人集中度；内容区新增本人文字长度、问号字符和本人常用词，与全员热词分开。
- **一些小数据**：字面“哈”字连发、全部单聊的 10 秒内回复、最长表情连发、报告生成日的同月同日对照；只呈现明确计数，不作情绪或关系推断。

### Fixed

- **百万级分析内存**：时间排序只保留有效消息引用，不再为每条消息同时物化 datetime 与元组，显著降低全历史报告峰值内存。
- **缓存并发与恢复**：跨进程文件锁保护快照提交；旧标签页和旧进程不能写回新工作区；损坏缓存显示错误，提交后清理失败不误报保存失败。
- **阅读器本机访问边界**：聊天页面、消息 API 与 Datasette 兼容层统一校验 Host，只接受当前回环地址和端口，降低 DNS 重绑定风险。
- **单聊深读布局**：两列指标不再复用三列表格的 20px 首列；新增 320–1440px 浏览器几何回归，防止中文标签逐字竖排。

## [2.0.0] — 2026-12-23

> 将旧版分散的图表脚本重写为本地聊天筛选、统计与离线报告工具，并增加本机微信 4.x 可选读取适配器。目标与验收见 [docs/GOALS.md](docs/GOALS.md)，证据见 [docs/research.md](docs/research.md)。

### Added

- **本地可视化工作台**：`weanalyse ui` / `ui.bat`，支持文件与目录导入、时间段、会话 / 消息类型 / 方向筛选、疑似营销提示、生成前数量预览和报告章节定制。
- **组合选择模块**：`selection.py` 提供可序列化配置、排除优先规则、会话活跃与发言人摘要；营销识别只提供建议，不自动过滤。
- **可选报告章节**：`render_report` / `write_report` 支持独立选择封面、高光、总览、时间、关系、内容、方法，并同步调整导航。
- **本地消息阅读器**：导入后和报告关联的 companion SQLite 可通过 Datasette 搜索与过滤；中文包含查询、联系人和热词深链均在本机运行。
- **深入统计**：逐年对照、仅本人发言视角、单聊会话段与可见响应间隔；方向或类型筛选破坏消息基线时关闭响应指标。
- **Windows 便携版**：PyInstaller onedir ZIP、源码包、SHA-256、第三方许可，以及标签触发的 GitHub Actions 构建与 Release。
- **新的包结构（`src/weanalyse/`）**：`models.py`、`sources/`（5 个适配器 + 公共层）、`analytics.py`、`text.py`、`anonymize.py`、`report/`（模板 / CSS / JS / ECharts 资源）、`cli.py`、`demo.py`；`pyproject.toml`（Python ≥ 3.11、console script、extras）。
- **统一数据模型与契约**：`Message` / `SourceInfo` / `Dataset`（16 种消息类型、4 种会话类型）、`filter_dataset`（含端点、`zoneinfo` 时区）、`AnalyticsPayload`（`schema_version = 1`）；来源 / 分析 / 渲染三层解耦。
- **5 种数据源**（`--format`）：
  - `legacy-ios`：旧 iOS `MM.sqlite` + `WCDB_Contact.sqlite`（只读 URI、`Chat_<32hex>` 表名白名单、`PRAGMA table_info`、群聊发送者解析、旧联系人 blob 兼容）；
  - `wda-json`：WeChatDataAnalysis 聊天 JSON（`isSent` / `renderType` / sender，zip / 目录 / 单文件）；
  - `wechatmsg-csv`：WeChatMsg / MemoTrace CSV（新旧两代列名、收发方向启发式 + warning）；
  - `weanalyse`：WeAnalyse 交换格式 WIF（`manifest.json` + `conversations.csv` + `messages.csv`，支持 zip / 内联单 CSV、round-trip）；
  - `wechat4`（新增，可选）：直接读取本机 Windows 微信 4.x 的 `db_storage`。通过 `wechatauto-replica>=1.3.0.13` 的只读 `WeChatDB`；`pip install -e ".[wechat4]"`；懒导入；缺包给出安装提示。
- **`wechat4` 路径归一化与读取**：接受 `xwechat_files` 根 / 账号目录 / `db_storage` / `Backup\<wxid>`；Backup 仅有 RMFH 元数据（`roam_device_info.dat`、`alt_name.dat`、`backup.attr` + 空 `Media`，无 ChatPackage），自动定位同账号 `db_storage` 并 warning。
  读取按 `create_time BETWEEN` 在 SQL 层过滤（`--from/--to` 下推到读取阶段）、按分片 `TimeStamp` 跳过无关分片、`fetchmany(2000)` 分批；`local_type` → kind；群聊发送者前缀剥离；Name2Id → 昵称；私有 SQL 接口失效时降级 `get_messages` 并 warning。
  本机规模样本的路径归一化与读取已经验证；公开记录不保留账号标识、精确会话数、消息量或个人时间跨度。
- **分析引擎**：`summary` 25+ 字段、`time`（daily / monthly / hourly / weekday / hour_weekday）、`relations`（Top 联系人 / 群聊 / 群内发言人 Top 3×8）、`content`（types / top_words / top_emojis / top_stickers）、全量 `conversations`、0–6 张 `highlights`、10 条 `methodology.notes`、warnings；`jieba` 分词 + 停用词 + 缺 jieba 正则降级；全部比例为 4 位小数、无 NaN/Inf。
- **匿名化**：`anonymize_dataset`（`--anonymize`）按出现顺序稳定映射 `好友 01` / `群聊 01` / `公众号 01` / `成员 01`；`conversation_id` → `anon-*`；`meta.source.path` / `note` 清空；正文与 warnings 中的已知名字同步替换（纯数字名字只改结构化字段）；非文本原始载荷只保留前 200 字符；匿名时词频排除「成员 / 好友 / 群聊 / 公众号 / 未知会话」代号词；`我` / `系统` 保留。
- **离线单文件报告**（`weanalyse.report.render_report` / `write_report`）：
  - 封面年轮 → 统计高光（最多 6 张）→ 01 总览（8 KPI + 月度趋势）→ 02 时间（日历热力 / 星期×小时 / 24h / 星期 / 连续活跃）→ 03 关系 → 04 内容（类型环图 / 词云 / 表情 / 贴纸）→ 05 方法与隐私；
  - CSS / JS / payload / **Apache ECharts 6.1.0**（1,121,883 bytes，Apache-2.0 头保留）全部内联，无 CDN、无外部字体与图片、无网络请求；
  - 响应式（≥ 360px）、打印 / PDF、锚点导航、阅读进度、`aria-label`、`prefers-reduced-motion`、无 JS 回退；`</script>` / `<!--` 注入防护、`textContent` 写入。
- **CLI**：`weanalyse demo | report | inspect | export | doctor`，`python -m weanalyse` 等价；中文帮助与可操作错误、退出码 0 / 1 / 2 / 130、`--debug`；`--from/--to/--timezone` 贯穿 report / inspect / export；`--save-json`、`--quiet`（report / demo）、`--open`。
- **WIF 交换格式**（`weanalyse export SOURCE --out DIR`，可 `--anonymize`）：`manifest.json` + `conversations.csv` + `messages.csv`（`is_self` 1/0/空、UTF-8-SIG、csv 转义换行）；用作留档 / 匿名 / 二次分析。
- **合成演示数据** `generate_demo(out_dir, seed=2025)`：legacy-ios 结构、完全虚构；2025 全年 **26,180 条**（非系统 26,000 + 系统 180）、**345 活跃天**、**28 会话**（20 好友 + 6 群 + 2 公众号）、峰值 12-31 **430 条**、最长连续 **45 天**、消息最多时段 **22:00**、Top 联系人 **林夏 4,939**、Top 群 **大学室友群 2,443**、Top 词 **哈哈 3,016**；确定性、生成 < 1 秒。
- **测试与 CI**：`tests/` 覆盖 5 个数据源、模型、分析口径、报告结构 / 注入、CLI 端到端、demo 确定性、wechat4 纯函数 / fake DB；`.github/workflows/ci.yml`（Ubuntu + Windows × Python 3.11 / 3.13 → pytest → ruff → demo 冒烟）。
- **文档**：新增 [docs/data-sources.md](docs/data-sources.md)、[docs/architecture.md](docs/architecture.md)、[docs/migration.md](docs/migration.md)、[docs/third-party.md](docs/third-party.md)、[docs/qa-report.md](docs/qa-report.md)；重写 `README.md`；新增本 `CHANGELOG.md`。
- **1.0 归档**：`SimpleMode/`、`ExpertMode/`、1.0 的 `run.bat`（现名 `run-2019.bat`）、旧 README 移入 [`archive/legacy-2019/`](archive/legacy-2019/README.md)，附归档说明，不再维护。
- **Windows 快捷入口**：根目录 `run.bat` 重写为 2.0 薄包装（`run.bat demo` / `run.bat report <路径> ...`，即 `python -m weanalyse %*`）。

### Fixed

- **Windows 双击入口**：`run.bat` / `ui.bat` 自动定位项目目录与可用 Python，直接使用仓库 `src`，失败时保留错误信息；双击 `run.bat` 默认打开 UI。
- **统计边界**：修正跨分片消息去重、分页停止、时间戳缺口、方向未知、多年窗口、榜单零值与深夜方向计数。
- **时间措辞**：任意日期窗口不再误用年度表述；只有完整自然年显示“全年”，生成当天截止的 YTD 不冒充全年。
- **文本时间时区**：CSV、WDA JSON、旧 iOS 与 WIF 的 naive 文本时间统一按请求的分析时区解析，不再随运行机器时区改变。

### Changed

- **公开文档与隐私**：重写 README，明确微信版本与数据源选择；Demo 截图均使用合成数据；移除真实账号标识、第三方无许可源码快照和宣传式统计措辞。

- **数据获取**：不再要求 iTunes → iTools 手动路径；新增 4.x 本机直读（首选）与 WDA JSON / CSV 导入；legacy-ios 只服务已经拿到的旧数据库。
- **默认时间范围**：去掉 `start_time = "2019-01-01"` 等硬编码；不传 `--from/--to` 时使用数据自身的最早 / 最晚日期；`--to` 含端点整天（修正旧版 `<= 00:00` 截断）。
- **深夜口径**：从 01:00–06:00 改为 **00:00–05:59**（小时 0–5），并写入方法论；全部日期 / 小时 / 星期按 `--timezone`（默认 `Asia/Shanghai`）计算。
- **统计范围**：`total_messages` 只算非系统消息（系统单列 `system_messages`）；消息类型从「仅好友」扩到全部非系统会话；`peak_day` 覆盖全部会话；「Top 联系人」只取 friend、「Top 群聊」只取 group。
- **展示**：29 个分散 HTML / TXT / PDF → **1 个单文件 HTML**；pyecharts 0.5.11 + PhantomJS → 内嵌 ECharts 6.1.0 + 自写 DOM/SVG；无 Node 构建。
- **依赖**：核心运行依赖为 `jieba>=0.42.1`，Windows 另含 `tzdata`；`dev` = pytest + ruff；`browser` = Playwright；`reader` = Datasette + Uvicorn；`wechat4` = wechatauto-replica。移除 numpy / pandas / matplotlib / lxml / pyecharts / pyecharts-snapshot / PyMySQL。Python 要求提升到 **≥ 3.11**。
- **错误处理**：适配层统一 `SourceError`（中文原因 + 下一步建议），CLI 不打印裸 traceback（`--debug` 才打印）；坏行 / 未知类型 / 方向未知写 warnings 而非静默或崩溃。
- **安全**：SQL 字符串拼接 → 参数化查询 + 只读 URI + 表名白名单；zip 防路径穿越 + 大小上限；HTML/JSON 转义、`textContent`；不再有硬编码 MySQL 口令或账号名单。
- **匿名化与文本指标**：`--anonymize` 把正文中的名字替换为代号，因此 `avg_text_length`、`total_text_chars`、`word_tokens_total`、词频榜与 top-word 高亮会变化；结构性总数 / 时间 / 关系统计保持不变（`time` 完全相等，`summary` 仅上述文本字段变化）。
- **文档入口**：README 第一屏改为「是什么 / 截图 / 怎么分析自己的数据 / 报告章节」；新增架构、迁移、数据源指南、研究、第三方许可与 QA 报告。
- **`--format` / CLI 行为**：格式列表扩展为 `auto / legacy-ios / wda-json / wechatmsg-csv / weanalyse / wechat4`；`inspect` / `export` 也支持 `--from/--to/--timezone`；`doctor` 新增 wechat4 可选依赖检查。

### Removed

- **旧入口与旧代码**：`SimpleMode/autoRun.py`、`ExpertMode/`、1.0 的 `run.bat`（归档为 `archive/legacy-2019/run-2019.bat`），不再维护；仓库根的新 `run.bat` 只是 `python -m weanalyse` 的薄包装。
- **不再移植的功能**（原因见 [docs/migration.md §5](docs/migration.md)）：地理词频（geoAnalyse，假「定位」）、未回复统计（Lonelydude，定义脆弱）、撤回率排行（文本匹配不可靠）、MySQL 专家模式（改由 WIF 取代）、5 分钟粒度时频、29 个分散文件、聊天原文 TXT 导出。
- **硬编码**：21 个唯一 `Chat_<md5>` id（49 处字面量）、15 个 special + 2 个 custom 账号名单、`2019-01-01` / `2019-12-31`、20 处 `1970-01-02` 日期占位、本机路径（`../../data`、`../../output`、`../../geodata`）与 MySQL 口令。
- **旧依赖**：`pyecharts==0.5.11`（62 处 `is_*` 旧参数）、`pyecharts-snapshot` / PhantomJS、numpy、pandas、matplotlib、lxml、PyMySQL。
- **旧默认值**：默认 `data/` 目录、`outputs/` 下几十个固定文件名、1.0 的 `run.bat` 每次 `pip install --upgrade` 最新依赖。

### Research

信息收集于 **2026-12-23**（外部数字为当日 GitHub / npm / PyPI 快照；完整来源、矛盾与未验证项见 [docs/research.md](docs/research.md) 与 [docs/data-sources.md](docs/data-sources.md)）：

- **1.0 审计**：15 个 Python 文件 / 2,730 行 / 68 个函数 / 0 个类；SimpleMode 与 ExpertMode 共享 21 个同名函数；49 处 `Chat_id` 字面量（21 个唯一值）；43 行 SQL 字符串拼接；20 处 `1970-01-02`；62 处 `is_*` pyecharts 参数；`pyecharts==0.5.11`（2018-09-09）；0 测试、0 CI、0 类型标注。
- **数据获取现状**：iOS 旧「明文 `MM.sqlite`」路径已过时；Windows 微信 4.x 的 `xwechat_files/<账号>/db_storage` 为 SQLCipher 4 加密 SQLite；社区主流入口是 WDA 导出与 WeChatMsg CSV。
- **工具生态快照**：WeChatDataAnalysis **4,749★**（2026-12-23 仍有提交）；WeChatMsg **42,380★**（原仓已停更）；PyWxDump **9,602★**（2025-10-20 删库）；AnnualReport **370★**；WeChat-Annual-Report-Generation **56★**；wx-dump-4j **2,738★**；wechat-analyzer **1★**；WeAnalyse 1.0 **23★**，最后 push 2020-03-01。
- **可视化现状**：`pyecharts 0.5.11` 是 2018 年的旧 API；**ECharts 6.1.0** 为 2026-05-19 最新（6.0.0 发布于 2025-07-30），Apache-2.0；选择本地内联而不是 CDN / Node / PhantomJS。
- **用户补充需求（2026-12-23）**：本机 Backup 仅含 RMFH 元数据，同账号 `db_storage` 可由可选第三方只读组件读取 → 决策：新增可选 `wechat4` 适配器，项目内不做解密；真实路径与个人统计不写入公开记录。
- **隐私 / 合规**：PIPL 第 72 条的个人 / 家庭事务例外不等于可以公开他人信息；PyWxDump 的律师函删库是现实警示 → 项目不内置解密，`wechat4` 只作显式可选的第三方只读适配器。

### Verification

- **测试**：`python -m pytest -o addopts="" -q` → **179 passed in 68.40s**（QA 复验，2026-12-23，Windows，Python 3.13.9；8 个测试文件：analytics 41、cli 46、demo 6、e2e 9、models 16、report 24、sources 24、sources_wechat4 13）。无网络、无真实聊天数据；demo 用合成数据。
- **Lint**：`ruff check src tests` → **All checks passed!**（2026-12-23；QA 收尾时复验，见 [docs/qa-report.md](docs/qa-report.md)）。
- **演示数据端到端**（QA 干净目录）：`weanalyse demo --seed 2025` → exit 0，**5.96 s**（复测 5.39 s；早期 4.87 s），峰值 RSS 99.8 MB；26,180 条（26,000 非系统 + 180 系统）、365 天 / 345 活跃日、28 会话（20 / 6 / 2）、峰值 12-31 430 条、最长连续 45 天、22:00 黄金时段、林夏 4,939、大学室友群 2,443、哈哈 3,016、[捂脸] 1,706；6 个 highlights、10 条 notes；
  分阶段 generate 0.78 s + load 0.22 s + analyze 1.44–2.43 s + write 0.02 s；`demo.html` 1,325,679 bytes。
- **legacy-ios 样本**：`weanalyse inspect examples/demo-ios --json` → `format: legacy-ios`、26,180 条、28 会话（friend 20 / group 6 / official 2）、2025-01-01 → 2025-12-31；`weanalyse report examples/demo-ios` 退出码 0。
- **wechat4 路径与数据**：`detect_format` 对 `xwechat_files` 根、账号目录、`db_storage`、Backup 路径均返回 `wechat4`；Backup 路径能解析到同账号目录并带 warning。`inspect`、raw report 与 `--anonymize` 均在本机规模样本上完成验收；账号、聊天内容和精确个人统计不纳入公开证据。
- **浏览器验收（QA，demo）**：`examples/screenshots/final/demo-verification.json`：桌面 1440×900 / 移动 390×844 均 0 console error / 0 page error / 0 failed request / 0 external request（请求只有本地 `report.html`）、无横向溢出；5 张 ECharts（6.1.0）、6 highlights、词云 45（桌面）/ 30（移动）词；打印样式隐藏导航 / 按钮；6/6 导航锚点。真实样本报告与匿名版也各通过（0/0/0，见 QA 报告）；最终 demo 截图在 `examples/screenshots/final/`。
- **QA 结论**：[docs/qa-report.md](docs/qa-report.md) → **通过（8/8 验收组）**，0 未解决阻断项；2 个低优先级文案小瑕疵（坏 zip 提示不够具体、空文件错误出现「。。」）已记录。
- **未验证 / 局限**：`wechat4` 仅在 Windows 本机微信 4.x / wechatauto-replica 1.3.0.13 组合上验证；macOS、其它微信版本与其它导出样本未验证；CI 未在 GitHub Actions 远端实际运行（仅本地 Windows / Python 3.13.9 实测）；超大规模全量未做 report 计时；匿名化不识别正文中的手机号等 PII；`--anonymize` 会改变文本派生指标（见 Changed）。详见 [docs/qa-report.md §9](docs/qa-report.md) 与 research.md。
