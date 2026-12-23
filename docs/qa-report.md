# WeAnalyse 2.0 · QA 独立验收报告

> 验收日期：2026-12-23（Asia/Shanghai，约 16:00–16:35） · 验收人：QA（独立于实现） · 结论：**通过（8/8 验收组）**
> 环境：Windows 11 家庭版 (10.0.26300) · Python 3.13.9 · PowerShell · Chrome 158.0.8127.108（Playwright 1.66.0）· WeChat 4.2.1.11（运行中）· wechatauto-replica 1.3.0.13
> 合成 Demo 数字可复现；真实样本只保留脱敏后的验收结论，个人统计与原始证据不入库。

## 0. 结论（先看这里）

**总体结论：通过。** 8 组验收清单全部通过，未发现未解决的阻断项（blocker）。

| # | 验收组 | 结果 | 关键证据 |
| --- | --- | --- | --- |
| 1 | 全量测试 / lint / CLI 自检 | ✅ 通过 | `179 passed`（68.40s；最终源码状态 16:38 复跑 82.29s）；`ruff check src tests` → All checks passed；`weanalyse --version` → 2.0.0；`doctor` 10 项通过、退出码 0 |
| 2 | 干净目录 `demo --seed 2025` + Playwright | ✅ 通过 | 退出码 0，5.96s，26,180 条 = 26,000 + 180，6 highlights；1440×900 与 390×844 控制台/页面错误 0、外部请求 0、无横向溢出、5 张 ECharts |
| 3 | 四类文件数据源隔离 + CLI 功能 | ✅ 通过 | legacy-ios / wda-json / wechatmsg-csv / weanalyse：inspect --json、含端点 from/to、--anonymize、--save-json、export→report roundtrip 全部通过 |
| 4 | wechat4 真实路径（脱敏） | ✅ 通过 | inspect / report / anonymize 均完成；Playwright 无错误；匿名化检查通过；不公开个人统计 |
| 5 | 性能 | ✅ 通过 | demo 5.96s（目标 <10s）；wechat4 本机样本性能与内存验收通过；真实规模数字脱敏 |
| 6 | 正确性抽查 | ✅ 通过 | total=sent+received+unknown、all=total+system、daily/monthly/hourly/weekday 求和、hour_weekday 7×24 方向、top_contacts 排序、匿名化结构数字一致——全部核对（详见 §6） |
| 7 | 文档一致性 | ✅ 通过（过程中发现的不一致已修） | 相对链接 0 断链（补上本文件后复验）；文档中 CLI 选项全部在 help 中存在；demo 数字逐项对上；快照数字按「实时增长」口径说明 |
| 8 | 边界 / 健壮性 | ✅ 通过（有 2 个低优先级文案小瑕疵） | 错路径/坏日期/倒置区间/空目录/坏 zip/坏 SQLite/空窗口等全部 exit 1 + 中文提示、无 traceback；用法错误 exit 2 |

**验收过程中发现并修复的问题（均已复验）**

| 严重度 | 问题 | 发现 / 处理 | 复验 |
| --- | --- | --- | --- |
| 高（会挂 CI） | README:252 与 `.github/workflows/ci.yml:27` 的 `weanalyse demo ... --quiet` 里 `demo` 没有 `--quiet`，实测 exit 2 | 16:10 QA 文档-帮助对齐检查发现 → cli 16:12 给 demo 加 `--quiet` 并补回归测试 | `weanalyse demo --quiet` 退出 0、stdout 0 B；help 列出；全量后 179 passed |
| 中（匿名化数字被改） | 匿名化曾把纯数字发送人名替换进全文，导致 warning 中的消息数失真 | 构造纯数字发送人样本复现 → 在 `_text_scrubbable` 排除 `isdigit()` 名字（结构化 sender 仍匿名） | 复验：anon warnings == raw warnings，消息数保持原样；name-only 泄漏扫描通过 |
| 中（匿名化词频失真） | 匿名化后标签词「成员」进入词频并影响年度热词高亮 | QA 匿名化对照时发现 → `analytics.count_words` 增加仅 anonymized 生效的 `extra_stopwords` | 复验：匿名代号退出热词榜，top-word 高亮恢复；真实词频数字不公开 |
| 低 | README 写「16 种归一化消息类型，系统消息除外」，实际 demo `content.types` 15 个（16 个枚举含 system，但 types 只统计 non-system） | QA 16:13 报 docs → docs 改为「归一化枚举共 16 种，system 单独计数，demo 中出现 15 种」 | 文案已核对 |
| 低 | 匿名 payload 的 `meta.source.note` 曾带「账号 wxid_…」与路径 | 16:07 QA 观察到 → Lead 在 `anonymize_dataset` 清空 `source.path/note` | 复验匿名 JSON/HTML 中 `wxid` 计数 0 |
| 低 | 并行编写期间测试计数曾不一致 | QA 汇总最终值并更新文档 | 公开文档不再记录真实样本快照；测试计数仅作历史记录 |

> 过程说明：验收期间其它成员仍在写文件（docs/cli/analytics）。最终源码状态（analytics.py mtime 16:30:31）上又独立复跑了一次全量：`179 passed in 82.29s` + ruff 全过（16:38）；随后用同一代码确认报告与截图。

---

## 1. 基线：测试、lint、CLI 自检

```powershell
python -m ruff check src tests        # -> All checks passed!
python -m pytest -o addopts="" -q     # -> 179 passed in 68.40s；最终源码状态复跑 82.29s
weanalyse --version                   # -> weanalyse 2.0.0
weanalyse doctor                      # -> 全部 10 项通过，exit 0
```

- **pytest：179 passed**（8 个测试文件；`tests/test_e2e.py` 为 QA 新增的 9 项黑盒 smoke，见下）。其中 1 项为本机真实 wechat4 窗口 smoke，无 `wechatauto` / 无真实数据时会自动 skip（CI 上即 178 passed + 1 skipped）。`pyproject` 里 `addopts=-q` 与命令行 `-q` 叠加会隐藏汇总行，统计时用 `-o addopts="" -q`。此前基线：164 → cli 加 `--quiet` 测试后 165 → analytics 匿名化回归测试 + QA e2e 后 179。
- **ruff：0 项**（`src` + `tests`）。中途出现的 W292（anonymize.py 末尾换行）已被 owner 修掉。
- **`weanalyse --help`** exit 0，列出 demo/report/inspect/export/doctor 与 `--version/--debug`；5 个子命令 `--help` 均 exit 0；`--format` 列出 `auto/legacy-ios/wda-json/wechatmsg-csv/weanalyse/wechat4`。
- **`doctor`**：10 项通过（Python 3.13.9、jieba 0.42.1、时区、核心模块、wechat4 可选依赖 1.3.0.13、报告接口、模板、ECharts、当前目录可写、outputs 可写），exit 0。
- **`python -m weanalyse` 与 `weanalyse`** 等价（e2e 全程用 `python -m weanalyse`，版本/doctor 用 console script 复核）。
- 新增测试文件：[tests/test_e2e.py](../tests/test_e2e.py)（9 项：demo 干净目录、payload 不变量、demo 匿名化、WDA/CSV/legacy/WIF 四源与 roundtrip、CLI 错误路径、Playwright 真实 demo 报告、可选 wechat4 本地窗口；无 wechatauto/无真实数据时自动 skip）。

---

## 2. Demo：干净目录端到端 + 浏览器验收

### 2.1 干净目录命令与结果

在空的临时工作目录（`%TEMP%\weanalyse-qa\demo-clean`）执行：

```powershell
weanalyse demo --out <tmp>\demo-data --report <tmp>\demo.html --seed 2025
# exit 0 · 5.96s（同代码复测 5.39s；更早 4.87s）· 进程峰值 RSS 99.8 MB
```

| 指标 | 实测 | 与 README 声明 |
| --- | --- | --- |
| 总消息 | **26,180** = 非系统 26,000 + 系统 180 | ✅ 一致 |
| 发出 / 接收 / 方向未知 | 9,938 / 16,062 / 0 | ✅ |
| 时间窗口 | 2025-01-01 → 2025-12-31（365 天，活跃 345 天） | ✅ |
| 会话 | 28 = 好友 20 + 群聊 6 + 公众号 2 | ✅ |
| 峰值日 / 消息最多时段 | 12-31 · 430 条；22:00–23:00 · 2,938 条 | ✅ |
| Top 联系人 / 群 | 4,939 条 / 2,443 条 | ✅（README 中的中文名与 payload 一致） |
| 最长连续 | 45 天（2025-11-17 → 2025-12-31） | ✅ |
| 热词 / 表情 | 「哈哈」3,016 次 / `[捂脸]` 1,706 次 | ✅ |
| highlights | **6** 个：peak-day, golden-hour, top-contact, longest-streak, top-word, top-emoji | ✅ |
| 顶层结构 | types 15、top_words 60、top_emojis 10、top_stickers 10、methodology.notes 10、warnings 1 | ✅ |
| 产物 | `demo-data/{MM.sqlite,WCDB_Contact.sqlite}` + `demo.html`（1,325,679 B） | ✅ 未写 out_dir 之外 |

### 2.2 Playwright（file://，系统 Chrome，headless）

用 `file://` 直接打开 demo.html；在 1440×900 与 390×844 两个视口各开独立 context。证据：[demo-verification.json](../examples/screenshots/final/demo-verification.json)。

| 检查 | 1440×900 | 390×844 |
| --- | --- | --- |
| console error | **0** | **0** |
| pageerror | **0** | **0** |
| `window.__weanalyseReport.errors` | 0 | 0 |
| 外部请求 | **0**（请求列表只有 `file://…/demo.html` 1 条） | 0 |
| 横向溢出 | `scrollWidth 1440 = clientWidth 1440` | `scrollWidth 390 = clientWidth 390` |
| `[data-chart-ready]` 图表 | 5（ECharts 6.1.0） | 5 |
| highlights | 6 | 6 |
| 词云词数 | 45 | 45 |
| 导航锚点 | 6/6 目标存在 | — |

- 打印样式（emulate_media=print）：masthead / nav / print 按钮隐藏，footer 仍显示，无溢出。
- 移动端有 119 个元素超出视口右缘，但全部位于 `#calendar-scroll` 这个**刻意横向滚动**的日历容器内；文档级 `scrollWidth==clientWidth==390`，不属于页面横向溢出。桌面端该数量为 0。
- 请求列表：`["file:///…/demo.html"]`（仅本地报告本身，无 CDN/字体/图片请求）。

### 2.3 最终截图（仅合成 demo 数据）

`examples/screenshots/final/`：

- [demo-hero.png](../examples/screenshots/final/demo-hero.png) · [demo-highlights.png](../examples/screenshots/final/demo-highlights.png) · [demo-overview.png](../examples/screenshots/final/demo-overview.png)
- [demo-time.png](../examples/screenshots/final/demo-time.png) · [demo-relations.png](../examples/screenshots/final/demo-relations.png) · [demo-content.png](../examples/screenshots/final/demo-content.png) · [demo-method.png](../examples/screenshots/final/demo-method.png)
- [demo-mobile.png](../examples/screenshots/final/demo-mobile.png)（390×844 首屏） · [demo-verification.json](../examples/screenshots/final/demo-verification.json)

> 既有的 `examples/screenshots/real/` 未改动、未覆盖（它引用的是 demo payload 的旧截图；README 已说明是合成数据）。真实微信数据截图只在 `outputs/qa-screens/`（被 .gitignore 忽略）。

---

## 3. 四类文件数据源隔离与 CLI 功能

用 tmp 下自建的小 fixture（合成、含边界日期）独立验证；**不读取真实微信数据**。所有断言均由 QA 脚本执行，未复用项目内测试断言。

| 数据源 | inspect --json（全量 / 过滤后） | `--from 2025-01-01 --to 2025-01-03`（含端点） | export→report roundtrip |
| --- | --- | --- | --- |
| wda-json（2 会话：好友 + 群） | format `wda-json`，12 条 / 2 会话 / 2024-12-31→2025-01-04 | **9 条**（非系统 8 = sent 2 + recv 6，system 1；2 会话；days=3；start/end 恰为窗口端点）；01-02..01-03 → 6 条；窗口外 3 条（含 23:59:59 / 00:00:00）被正确排除 | export 9 条 → inspect `weanalyse` → report：summary/time/top_contacts 与直接 report 相同（mismatch `{}`） |
| wechatmsg-csv（旧英文列，含 IsSender） | format `wechatmsg-csv`，6 条 / 1 会话 | **5 条**（非系统 4 = sent 2 + recv 2，system 1）；text 3 + image 1；days=3 | export 5 条 → report：summary/time 相同；manifest count=5 |
| legacy-ios（`examples/demo-ios`） | format `legacy-ios`，26,180 条 / 28 会话 | inspect 415 条（2025-03-01→07）；report payload 408 非系统 = sent 157 + recv 251，system 7；days=7；与独立 `filter_dataset` 计数一致 | export 415 条 → report：summary/time/top contacts 相同 |
| weanalyse（WIF，由 export 生成） | format `weanalyse`；manifest `weanalyse-interchange` count 正确 | 由上面的 export 直接覆盖（WDA 9、CSV 5、legacy 415） | WIF→WIF 再次 roundtrip 通过 |

- **`--anonymize`（WDA 小 fixture）**：`summary` / `time` 与匿名前一致（无文本长度相关差异）；top_contacts → `好友 01`，top_groups → `群聊 01`，speakers → `成员 01`/`我`；原名字 `测试好友甲 / 测试群乙 / 群友丙` 在 JSON 与 HTML 中均为 **0** 次。legacy 过滤窗口匿名化后：原 top 10 联系人/群名 0 泄漏，summary/time 一致。
- **`--save-json`**：保存的 JSON 与 HTML 内嵌 `#weanalyse-data` 完全相等（逐字节 JSON 结构比较），`meta.anonymized` 正确。
- **`--quiet`**：成功时 stdout 为空（已验证 report/demo），错误仍输出。
- **`inspect --json`**：输出为纯 JSON（无额外文字），含 `format, path, label, note, messages, conversations, start, end, days, timezone, types, warnings, conversation_kinds`。
- **自动识别**：四个来源的 auto detect 均得到预期 format（未强制 `--format`）；`examples/demo-ios` → legacy-ios；zip / 目录 / 单文件逻辑沿用项目 tests 覆盖。

---

## 4. wechat4（本机微信 4.x）路径验收（已脱敏）

真实样本仅用于本机只读验收。公开 QA **不记录真实账号、完整路径、精确会话 / 消息数量、聊天时间分布、热词或联系人信息**；原始报告与 payload 只放在被忽略的 `outputs/`。

### 4.1 路径与读取

- `xwechat_files` 根、账号目录、`db_storage` 与 Backup 路径均完成识别测试。
- Backup 只有 RMFH 元数据时，能够给出说明并定位同账号 `db_storage`；找不到时返回可操作错误。
- 带年度窗口的 `inspect` 与 `report` 均成功；日期条件下推到读取阶段，实时数据库以当次结果为准。

### 4.2 报告与匿名化

- 同一份本机快照分别生成 raw 与 anonymized 报告；消息总量、时间与结构性关系统计一致。
- 联系人、群名、发言人与账号路径在匿名产物中替换或清空；文本派生指标随名字替换变化，符合方法说明。
- 仅记录验证结论，不公开 raw 数字、名称样本、精确泄漏扫描计数或真实 Top 内容。

### 4.3 浏览器与证据边界

- raw / anonymous 报告均完成桌面与移动宽度检查：无控制台错误、页面错误、外部资源请求或横向溢出。
- 真实报告截图与验证 JSON 仅保存在本机 `outputs/qa-screens/`，不进入 `examples/`。仓库中的宣传与 Demo 截图全部来自合成数据。

---

## 5. 性能与内存

测量：`time.perf_counter()` 墙钟 + psutil 进程 RSS 轮询（峰值），Windows / Python 3.13.9，本机（有其它 agent 短暂竞争时已标注；最终数据取安静时刻）。

| 流程 | 墙钟 | 峰值 RSS | 目标 / 结论 |
| --- | --- | --- | --- |
| `weanalyse demo --seed 2025`（干净 cwd，含启动） | **5.96s**（复测 5.39s；早期 4.87s） | 99.8 MB | 合同 <10s → 通过 |
| demo 内部分阶段（in-process，已 import） | generate 0.78s + load 0.22s + analyze 1.44–2.43s + write 0.02s | peak_wset ~106.5 MB | 分析 3 万条 ≤3s 目标：通过 |
| `wechat4` 本机规模样本 | inspect / raw report / anonymize 均完成 | 原始性能记录不入库 | 通过；实际耗时以本机复测为准 |

- **演示 <10s**：通过（5.0–6.0s）。
- 真实样本只保留“已完成性能与内存验收”的结论，不公开精确消息规模、聊天时间点或内容分布。
- 未测：超大规模全量 report 计时与 10 万条合成报告性能；本机年度窗口已完成完整性能验收。

---

## 6. 正确性抽查（基于 payload，独立重算）

**demo（26,000 非系统）**：

- `total(26000) = sent(9938) + received(16062) + unknown(0)`；`all(26180) = total + system(180)`。
- `daily`/`monthly`/`hourly`/`weekday` 的 total 求和都 = 26,000；daily 长度 = days = 365；active_days = 345 = daily 中 total>0 的天数；peak_day = max(daily)（并列取早）；longest_streak 重算 = 45 天（11-17→12-31）；busiest_hour=22 ✅；busiest_weekday 重算一致；文本 21,047 + 媒体 = 26,000；`content.types` 求和 = 26,000 且 text count = 21,047。
- **hour_weekday 方向**：7×24；7 个行和 == weekday 各值、24 个列和 == hourly 各值；并把 demo 原始 Dataset 按 Asia/Shanghai 独立重算 → `hour_weekday` 完全相等（weekday 0=周一，hour 0..23）。daily / hourly / weekday / 收发方向也逐项相等。
- `top_contacts` 降序、share = messages/total、`conversations` 28 条求和 = total；top_words 按 count 降序、share 与 word_tokens_total 相符。

**wechat4 本机样本（脱敏）**：

- raw 与 anonymous 的不变量检查均通过：收发与未知方向、系统消息、日 / 月 / 小时 / 星期分桶、会话合计和 `hour_weekday` 方向一致。
- 同快照 raw↔anon 的结构性统计一致；文字长度、字数与词频等文本派生指标随名字替换变化，符合预期。公开记录不保留真实公式中的个人数值、Top 词或内容分布。



---

## 7. 文档一致性

检查范围：README、CHANGELOG、docs/*.md、archive/legacy-2019/README.md 的相对链接与 CLI 选项；README 数字/结构声明逐项对照 payload。

- **链接**：初检 76 条 → 3 条断（都是 `docs/qa-report.md` 尚不存在）；本文件写入后复验 **87 条 / 0 断链**（相对路径按所在 md 解析）。
- **命令/选项**：文档中出现的所有 `--option`（除讲 pip 的 `--upgrade`）都在 `weanalyse --help`/子命令 help 里；发现的唯一真实问题 `demo --quiet` 已由 cli 修好并复验（见 §0）。
- **README 数字**：26,180=26,000+180、345/365 天、45 天 streak（11-17→12-31）、28=20+6+2、峰值 12-31·430、22:00–23:00、4,939 / 2,443、哈哈 3,016、[捂脸] 1,706、8 KPI（DOM `.kpi__label` ×8）、5 张 ECharts、10 条 notes、15 个非 system 类型——逐项对上。
- **旧项目统计**（research/architecture）：AST 复算 archive/legacy-2019 → 15 个 .py / **2,730** 行 / **68** 函数 / **0** 类；SimpleMode 与 ExpertMode 共享 **21** 个同名函数；`1970-01-02` 出现 **20** 次——与文档一致。
- **真实样本脱敏**：旧 QA 中的精确个人快照已移除；公开文档只保留验证结论和合成 Demo 数字。实时数据库始终以当次 `inspect` 为准。
- **README 五种数据源**：wechat4 安装、路径形态、Backup=RMFH 元数据、隐私边界与版本兼容矩阵均已写明（README「微信版本与数据源怎么选」「隐私与分享前检查」）。
- **docs/architecture.md 口径** 与实现一致（357 vs 370 的说明、unknown_direction 计入 total 的 warning、hour_weekday 方向等）。

---

## 8. 边界与健壮性抽查

均用真实 CLI 子进程执行（输出经 UTF-8 捕获）；**无 traceback**；错误为中文并带下一步建议。

| 场景 | 退出码 | 结果 |
| --- | --- | --- |
| `report` 不存在的路径 | 1 | 「错误：找不到数据源：…」+ 路径检查建议 |
| `inspect` 不存在路径 | 1 | 同上 |
| `--from 2025-13-40`（非法日期） | 1 | 「无法解析日期 … YYYY-MM-DD」 |
| `--from 2025-06-01 --to 2025-01-01`（report / inspect） | 1 | 「开始日期 … 不能晚于结束日期」 |
| 空目录 | 1 | 「无法自动识别数据源格式」+ 支持格式/下一步 |
| 损坏 zip（`PK\x03\x04 …` 非 zip） | 1 | 无法自动识别格式（提示含 zip）；见下方小瑕疵 |
| 假 sqlite（`--format legacy-ios`） | 1 | 「读取 … 失败：file is not a database」+ 重新导出建议 |
| 坏 JSON（`--format wda-json`） | 1 | 「未能从 WeChatDataAnalysis JSON 中读取到任何消息…」 |
| 空 CSV（`--format wechatmsg-csv`） | 1 | 「未能从 CSV 中读取到…」+ 列名建议 |
| 合法日期窗口内无数据（`--from 2030-01-01 --to 2030-01-02`） | 1 | 「按所选日期范围过滤后没有剩余消息（原数据 26,180 条…）」 |
| `--format nonsense` | 2 | argparse 中文错误（列出合法取值） |
| 未知时区 `Mars/Olympus` | 1 | 「未知时区 … IANA 时区名」 |
| `--top -1` | 1 | 「--top 不能为负数」 |
| `export` 缺 `--out` | 2 | argparse 中文错误：缺少必需参数 |
| 未知子命令 | 2 | 中文 usage |
| `doctor` | 0 | 10 项通过 |

**低优先级文案小瑕疵（不影响通过）**：

1. 损坏 zip 的提示是通用的「无法自动识别数据源格式」（末尾列举格式含 .zip），没有更具体的「zip 无法解压/已损坏」；tests 的现有断言只要求消息含 zip。
2. 空 JSON / 空 CSV 的错误里出现「。。」重复句号（如「…line 1 column 2 (char 1)。。 下一步：…」）。

---

## 9. 已知限制与未解决风险

1. **实时数据库会变**：wechat4 结果是时点快照，复现时数字可能不同。公开文档不保留真实快照，只记录「以当次 inspect 为准」。
2. **`--anonymize` 会改变文本派生指标**：结构性总数/时间/关系统计保持不变，但 `avg_text_length`、`total_text_chars`、`word_tokens_total`、词频榜与 top-word 高亮计数会随名字→标签替换而变；会话并列项的排序也可能改变。README 已明确说明这一点。
3. **匿名化不是 PII 全清**：只替换已知的会话名/发送人名，不识别正文里的手机号、地址等（README 已声明）；名字 literal 扫描曾发现跨生成标签边界的巧合命中（非漏洗），不保留真实名称或计数；纯数字发送人名按修复策略不参与正文替换（结构化 sender 仍匿名）。对外分享前仍需自查。
4. **wechat4 的环境约束**：仅 Windows + 已登录本机微信 4.x + 64 位 Python + wechatauto-replica 1.3.0.13（WeChat 4.2.1.11 上实测）；依赖第三方私有接口，微信升级可能失效；只读本地工作副本。无真实数据/无 wechatauto 时测试自动 skip，不阻塞 CI。
5. **浏览器验收范围**：仅 headless Chrome 158（Playwright）1440×900 / 390×844；未测 Firefox/Safari、真机、屏幕阅读器；打印仅为 `emulate_media(print)` 断言，未实际导出 PDF；360px 最小宽与 reduced-motion 仅由现有 `tests/test_report.py` 覆盖，本轮 QA 未重新截图。
6. **CI 未实际跑**：`.github/workflows/ci.yml` 的 GitHub Actions 矩阵（Ubuntu/Windows × 3.11/3.13）本次未在远端执行；所有命令在本地 Windows/Python 3.13.9 实测。
7. **性能边界**：未对超大规模全量做 `report`/`--anonymize` 的端到端计时；本机年度窗口已完成验证，但未测 10 万条合成数据报告耗时（现有测试只断言 3 万条 analyze <3s）。
8. **时间分桶不含 unknown 字段**：当 `unknown_direction>0` 时，`time.daily/hourly/weekday` 的 `total ≠ sent+received` 是合同形状所致；差值合计 = summary.unknown_direction，warnings 有说明。消费方请以 summary 的 unknown 为准。
9. **命名易混**：`examples/screenshots/real/` 是旧 demo payload 截图（README 有说明），不是真实微信数据；真实数据截图只在 `outputs/qa-screens/`（gitignored，不能入库/提交）。

---

## 10. 证据文件与复现

| 内容 | 路径 |
| --- | --- |
| 本报告 | `docs/qa-report.md` |
| QA 独立 e2e 测试（9 项） | `tests/test_e2e.py` |
| 最终 demo 截图 + 浏览器证据 | `examples/screenshots/final/`（demo-*.png、demo-verification.json） |
| 真实数据截图 + 浏览器证据（gitignored） | `outputs/qa-screens/`（real-*.png / anon-*.png / real-verification.json / anon-verification.json） |
| 真实报告/JSON（gitignored） | `outputs/wechat4-2026-report.html`、`outputs/wechat4-2026.json`、`outputs/wechat4-2026-anonymized-report.html`、`outputs/wechat4-2026-anonymized.json` |

```powershell
# 1) 全量测试 / lint
python -m pytest -o addopts="" -q     # 179 passed in 68.40s（最终源码状态复跑 82.29s）
python -m ruff check src tests         # All checks passed!

# 2) demo + 浏览器验收（干净 cwd）
weanalyse demo --out <tmp>\demo-data --report <tmp>\demo.html --seed 2025
# Playwright：file:// 打开 demo.html，1440×900 / 390×844；见 examples/screenshots/final/demo-verification.json

# 3) wechat4 真实路径（可选依赖；不依赖真实数据的测试会自动 skip）
weanalyse inspect "D:\path\to\xwechat_files" --json --from 2026-01-01 --to 2026-12-31
weanalyse report "D:\path\to\xwechat_files" --from 2026-01-01 --to 2026-12-31 `
  --out outputs\wechat4-report.html --save-json outputs\wechat4.json
weanalyse report "D:\path\to\xwechat_files" --from 2026-01-01 --to 2026-12-31 `
  --anonymize --out outputs\wechat4-anonymized.html --save-json outputs\wechat4-anonymized.json
```

**QA 自用脚本（临时目录，未入库）**：`%TEMP%\weanalyse-qa\` 下的 `qa_demo_measure.py`（demo 计时/内存）、`qa_playwright.py`（file:// 验收+截图）、`qa_sources_e2e.py`（四源 fixture）、`qa_edge_cases.py`、`qa_final_checks.py`、`qa_leak_namescan.py`、`qa_phases.py`、`qa_freeze_pair.py`（同快照 raw/anon 对照）。原始输出：`demo-summary.json`、`final-checks.json`、`w4-report-timings-final.json`、`w4-freeze-timings.json`、`phase-*.json`。

---

*QA 独立验收 · 结论：通过（8/8 验收组，0 未解决阻断项） · 2026-12-23*
