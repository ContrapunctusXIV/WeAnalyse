# WeAnalyse 2.0 · 架构与设计决策

> 版本：2.2.0 · 维护日期：2026-12-25
> 配套文档：[GOALS.md](./GOALS.md)（目标与验收）、[CONTRACT.md](./CONTRACT.md)（实现契约）、[research.md](./research.md)（证据）、
> [data-sources.md](./data-sources.md)（数据获取）、[migration.md](./migration.md)（1.0 → 2.0）。

本文回答三个问题：**为什么这样设计、代码怎么分层、以后怎么扩展**。所有指标口径以 `analytics.py` 与报告「方法与隐私」章节为准。

## 1. 目标与约束

**目标**：把合法取得的个人微信聊天记录转为可离线阅读、口径明确的本地统计报告；让开发者复用同一套数据适配、分析引擎与报告渲染能力。

从目标直接推导出 7 条约束（完整版见 [GOALS.md §6](./GOALS.md)）：

1. **目标优先**：每个指标必须回答用户的一个问题；不做只为炫技的指标。
2. **本地优先、最小依赖**：运行期只依赖标准库 + `jieba`；ECharts 随包内联；不依赖 Node、CDN、在线字体。
3. **契约先行**：`Message / Dataset → AnalyticsPayload → HTML` 三层只通过显式数据结构耦合。
4. **口径可解释**：所有数字有定义、写入 `methodology.notes`；不造无依据结论。
5. **错误可操作**：用户看到中文原因 + 下一步建议，而不是 traceback。
6. **演示即测试**：`weanalyse demo` 既是第一次体验，也是端到端冒烟测试。
7. **旧版是档案不是包袱**：1.0 的实现不迁移，只归档；功能按目标重新取舍。

**明确不做**（非目标）：自研解密/密钥提取、实时监控、上传与云同步、人格/情绪/关系健康度判断、写回微信格式、访问他人设备。

## 2. 目标 → 设计决策速查

| 用户要完成的事 | 设计决策 | 代码落点 |
| --- | --- | --- |
| 「一条命令出报告」 | 统一 CLI + 同一分析/渲染管线；`demo` 一条命令跑通全链路 | `cli.py`、`demo.py` |
| 「我的数据来源五花八门」 | 5 个适配器 + 自动格式识别；全部产出同一个 `Dataset` | `sources/` |
| 「今年 / 2026 年 / 某段」 | 显式 `--from/--to`（含端点、按 `--timezone` 本地自然日）；不再写死 2019 | `models.filter_dataset`、CLI、`wechat4` SQL 下推 |
| 「报告能读、能分享」 | 单文件自包含 HTML；书刊式章节；最多 7 张高光；响应式 + 打印 + a11y | `report/` |
| 「数字是怎么算的？」 | 每条口径进 `methodology.notes`；warnings 显式呈现 | `analytics.py`、报告第 05 章 |
| 「分享不想泄露名字」 | 稳定匿名化 + `--anonymize`；报告零外链请求 | `anonymize.py`、`report/` |
| 「旧 MM.sqlite 还能用吗？」 | 重写 `legacy-ios` 适配器，只读、参数化、表名白名单 | `sources/legacy_ios.py` |
| 「直接读我现在电脑上的微信 4.x」 | 新增可选 `wechat4` 适配器：第三方只读组件、懒加载；`--from/--to` 下推 SQL，避免无谓的全量扫描 | `sources/wechat4.py` |
| 「开发 / 研究者可复用」 | 稳定 payload (`schema_version=1`) + WIF 交换格式 + `inspect` / `export` | `analytics.py`、`sources/interchange.py` |

## 3. 总体架构

```text
                    ┌─ 用户输入：文件 / 目录 / .zip / xwechat_files / Backup\<wxid>
                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ weanalyse.sources                                                           │
│   detect_format(path) → "legacy-ios" | "wda-json" | "wechatmsg-csv" | ...   │
│   load_dataset(path, format="auto", start=None, end=None, timezone=...)     │
│   ┌────────────┬─────────────┬────────────────┬────────────┬─────────────┐  │
│   │ legacy_ios │  wda_json   │ wechatmsg_csv  │ interchange│  wechat4    │  │
│   │ MM.sqlite  │  WDA JSON   │ WeChatMsg CSV  │ WIF 读写   │ 4.x SQLite  │  │
│   └────────────┴─────────────┴────────────────┴────────────┴─────────────┘  │
│   输出：Dataset(messages=[Message], source=SourceInfo, warnings=[str])      │
└─────────────────────────────────────────────────────────────────────────────┘
                    │
                    ▼
    models.filter_dataset（含端点、按 tz 自然日）  ──→  anonymize.anonymize_dataset（可选）
                    │  （wechat4 在 SQL 读取阶段先做同一日期区间过滤）
                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ weanalyse.analytics.analyze + weanalyse.text.count_words                   │
│   → AnalyticsPayload（JSON，schema_version=1）                              │
└─────────────────────────────────────────────────────────────────────────────┘
        │                         │                          │
        │                         │                          └─→ --save-json / inspect --json
        │                         └─→ weanalyse.sources.write_interchange → WIF 目录 / zip
        ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ weanalyse.report.render_report(payload) / write_report(payload, out_path)   │
│   template.html + report.css + report.js + __DATA__(JSON) + ECharts 6.1.0   │
│   → 单文件 HTML（约 1.3 MB，全部内联）→ 浏览器 file:// 打开 / 打印 PDF       │
└─────────────────────────────────────────────────────────────────────────────┘

薄编排层：weanalyse.cli —— demo / report / inspect / export / doctor
```

**边界规则**：只有 `sources/` 知道微信的原始 schema；`analytics.py` 与 `report/` 只读 `Dataset` 与 `AnalyticsPayload`，
不会 import 任何一个适配器，也不知道 SQLite / JSON / CSV 的区别。`cli.py` 只做参数校验、串联和用户文案，不含分析公式。

## 4. 模块职责

| 模块 | 职责 | 不做什么 |
| --- | --- | --- |
| `models.py` | `Message` / `SourceInfo` / `Dataset` 数据模型；`MESSAGE_KINDS`（16 种）、`CONVERSATION_KINDS`（4 种）；`parse_date`、`get_zoneinfo`、`filter_dataset`、`dataset_date_range` | 不读文件、不统计 |
| `sources/__init__.py` | `SourceError`、`SUPPORTED_FORMATS`、`FORMAT_LABELS`、`detect_format`、`load_dataset`、`write_interchange`；zip 解包、错误统一翻译、按 timestamp 排序 | 不含任何具体格式的字段解析 |
| `sources/_common.py` | 共享工具：时间戳归一化、文本清洗、内容特征判型、安全 zip 解压、只读 SQLite URI、`make_dataset`、`SourceError` | 不实现任一适配器的整体流程 |
| `sources/legacy_ios.py` | 旧 iOS `MM.sqlite` + `WCDB_Contact.sqlite`；`Chat_<md5>` 表名白名单；`Des`/`Type` 映射；群聊发送者解析；联系人备注 blob 解析 | 不解密（旧库约定为明文 SQLite）|
| `sources/wda_json.py` | WeChatDataAnalysis JSON（单文件 / 目录 / zip）；`isSent`、`renderType`、sender 回退、会话类型 | 不解析 WDA 的其它资产（朋友圈等）|
| `sources/wechatmsg_csv.py` | WeChatMsg / MemoTrace CSV；流式读取与本地日窗口下推；单文件多 `TalkerId` 拆分；`IsSender` 优先，缺失时启发式并 warning | 不猜造 `is_self`，不把汇总文件归为一个会话 |
| `workspace_store.py` | 版本化 SQLite 工作区快照 + 原子状态提交；跨重启恢复数据与界面状态；只清理自身缓存 | 不使用 pickle，不修改或删除原始数据 |
| `sources/interchange.py` | WIF 读写：`manifest.json` + `conversations.csv` + `messages.csv`；也接受内联单 CSV | 不做分析 |
| `sources/wechat4.py` | 可选本机微信 4.x 直读：路径归一化（含 Backup → 同账号 `db_storage`）；懒导入 `wechatauto`；按 `create_time` 区间查 `Msg_%` 分片；发送者/类型/前缀归一化；失败降级 `get_messages` | **不做解密、不读进程内存**（由 `wechatauto-replica` 完成）|
| `analytics.py` | 单遍聚合 `Dataset → AnalyticsPayload`；时间 / 关系 / 内容、6 类 highlights、10 条 methodology notes、warnings、舍入 | 不读写文件、不渲染 HTML |
| `text.py` | jieba 分词（缺 jieba 时正则降级并 warning）、停用词、词频、方括号表情提取 | 不做情感分析 / 词性分析 |
| `anonymize.py` | 稳定匿名化 `Dataset`：好友 01 / 群聊 01 / 公众号 01 / 成员 01；文本和 warnings 中的已知名字同步替换；`conversation_id` 也换成 `anon-*` | 不识别手机号等正文 PII |
| `report/__init__.py` | `render_report(payload) -> str`、`write_report(payload, path) -> Path`；服务端 HTML 拼接、转义、缺失字段兜底、章节与图表容器 | 不做统计；不内嵌全部消息正文 |
| `report/template.html` | 页面骨架与 `%%TOKEN%%` 占位符（CSS / NAV / COVER / HIGHLIGHTS / OVERVIEW / TIME / RELATIONS / CONTENT / METHOD / FOOTER / ECHARTS / DATA / JS 等），由 `render_report` 一次替换 | 不含业务逻辑 |
| `report/report.css` / `report.js` | 时光档案视觉、响应式、打印、reduced-motion；ECharts 配置、日历 / 词云 / 年轮、阅读进度、tooltip、print 重排 | 不读取外部资源 |
| `report/assets/echarts.min.js` | Apache ECharts **6.1.0** 官方构建原样内联（1,121,883 bytes；Apache-2.0 头保留；SHA-256 见 [third-party.md](./third-party.md)）| 不联网、不改写 |
| `demo.py` | `generate_demo(out_dir, seed=2025)`：确定性合成 legacy-ios 数据（26,180 条、28 会话、2025 全年），有故事分布（年末峰值、streak、22 点、热词/表情）| 不写 out_dir 之外；不使用真实数据 |
| `cli.py` / `__main__.py` | argparse CLI；`demo/report/inspect/export/doctor`；中文提示、退出码、`--debug`；`python -m weanalyse` 等价入口 | 不含业务统计 |
| `run.bat` | Windows 薄包装：`python -m weanalyse %*`；无参数显示帮助 | 不含任何业务逻辑 |
| `pyproject.toml` | 包元数据、`requires-python >= 3.11`、运行期依赖 `jieba`、extras `dev` / `browser` / `wechat4`、console script、package-data | — |
| `tests/` | pytest：5 个数据源、模型、分析口径、报告结构/注入、CLI 端到端、demo 确定性、wechat4 纯函数与 fake DB | 不依赖网络与真实数据 |
| `.github/workflows/ci.yml` | Ubuntu + Windows × Python 3.11 / 3.13：pytest → ruff → demo 冒烟 | — |

## 5. 数据模型与契约

### 5.1 `Message`（`dataclass(slots=True)`，一条归一化消息）

| 字段 | 类型 | 约定 |
| --- | --- | --- |
| `timestamp` | `int` | Unix epoch **秒**（UTC 绝对值）；展示时按 `--timezone` 分桶 |
| `conversation_id` | `str` | 同一数据源内稳定；**不直接展示** |
| `conversation_name` | `str` | 展示名：备注 / 群名 / 公众号名；缺失填 `未命名会话` 或 id |
| `conversation_kind` | `str` | `friend` / `group` / `official` / `unknown` |
| `is_self` | `bool \| None` | `True`=我，`False`=对方，`None`=无法判断（系统消息一律 `None`）|
| `sender` | `str` | 展示名；自己固定 `我`，系统 `系统`，未知 `未知` |
| `kind` | `str` | 16 种之一：`text image voice video sticker link location card call file transfer redpacket quote applet system other` |
| `text` | `str` | 文本消息为正文；非文本可留一句摘要；系统消息保留原文 |

`MESSAGE_KIND_LABELS` 与 `CONVERSATION_KIND_LABELS` 提供中文标签（如 `sticker → 表情`、`official → 公众号`）。
`normalize_message_kind()` / `normalize_conversation_kind()` 支持中英文别名（来源适配器用）。

`SourceInfo(format, path, label, note)` 记录来源；`Dataset(messages, source, warnings)` 增加 `warnings: list[str]`。
所有适配器必须返回**按 `timestamp` 升序**的 `Dataset`；`conversation_name` / `sender` 不得为空串；未知类型归 `other`；未知会话类型归 `unknown`。

### 5.2 日期过滤（唯一口径）

```python
def filter_dataset(dataset, *, start=None, end=None, timezone="Asia/Shanghai") -> Dataset
```

- `start` / `end` 是 `YYYY-MM-DD`（也接受 `date`），**含端点**；按 `timezone`（`zoneinfo.ZoneInfo`）的自然日换算成 epoch 秒。
- `start` 与 `end` 都传且 `start > end` → `ValueError`（中文）；未知时区 → 带建议的 `ValueError`。
- `wechat4` 在 `load_dataset` 读取阶段就用同样的区间（`create_time BETWEEN` 下推）过滤；其余适配器加载后再走 `filter_dataset`。
- 统计窗口由过滤后的数据自身决定：`window = [min(timestamp), max(timestamp)]` 的本地自然日（**含系统消息**）。

### 5.3 `AnalyticsPayload`（`schema_version = 1`）

顶层键全部必须存在（只增不减）：`schema_version`、`meta`、`summary`、`highlights`、`time`、`relations`、`content`、`conversations`、`methodology`、`warnings`。

```text
meta       title / generator / generated_at / timezone / source{format,label,note} / period{start,end,days,active_days,label} / anonymized / privacy
summary    25+ 个标量：total_messages, sent, received, unknown_direction, sent_ratio, system_messages, all_messages, active_days, days, ... peak_day, longest_streak ...
highlights 0–7 张：{id, kicker, title, value, body, tone}；tone ∈ coral | jade | gold | ink | sky
time       daily[] / monthly[] / hourly[24] / weekday[7] / hour_weekday[7][24]
relations  longest_chat_streak / top_contacts[] / top_groups[] / group_speakers[]
content    types[] / top_words[] / word_tokens_total / top_emojis[] / top_stickers[] / sticker_count
conversations 全量会话（含 official 与 unknown），按消息量降序
methodology.notes 10 条口径说明；warnings 去重后的数据提示
```

payload 必须能通过 `json.dumps(..., ensure_ascii=False, allow_nan=False)`：所有比例 / 平均值为 4 位小数，禁止 NaN / Inf。
`generated_at` 默认是 `datetime.now().astimezone().isoformat(timespec="seconds")`，测试可注入固定值。

### 5.4 WIF（WeAnalyse Interchange Format，`version: 1`）

```text
manifest.json       {format:"weanalyse-interchange", version:1, exported_at, generator, count, conversations, source{...}}
conversations.csv   conversation_id,conversation_name,conversation_kind
messages.csv        timestamp,conversation_id,is_self,sender,kind,text      # is_self: 1 / 0 / 空；utf-8-sig
```

CSV 用 Python `csv` 模块转义逗号、引号与换行，UTF-8-SIG。`load_dataset` 接受 WIF 目录、zip，或带 `conversation_name` 等列的单文件内联 CSV。
WIF 是「一键留档 / 匿名后再分析 / 换参数重渲染」的稳定中间层，也取代了 1.0 的 MySQL 专家模式。

## 6. 数据流

`weanalyse report <SOURCE>` 的完整路径：

1. **解析参数**：`argparse` 校验 `--from/--to` 格式、`--top/--max-words` 非负；非法参数退出码 2。
2. **识别格式**：`format=auto` → `detect_format(path)`；显式 `--format` 则直接使用。
3. **加载**：`load_dataset(path, format=..., start=..., end=..., timezone=...)`。zip 解到临时目录（只解数据文件）；适配器产出 `Dataset`；
   空数据、坏文件、不支持的格式统一转成 `SourceError`（中文原因 + 下一步）。
4. **过滤**：`filter_dataset(dataset, start, end, timezone)`（wechat4 已在 SQL 里先过滤）；过滤后为空 → 可操作的 `_CliError`。
5. **匿名化**（可选）：`anonymize_dataset(dataset)` → 已替换名字的副本。
6. **分析**：`analyze(filtered, timezone=..., title=..., top_n=..., max_words=..., anonymized=...)` → payload。
7. **渲染**：`write_report(payload, args.out)`；`--save-json` 另存 payload；`--open` 用 `webbrowser.open`。
8. **摘要**：默认打印时间范围、消息数、会话构成、Top 联系人 / 群聊、前 3 条 highlights、输出路径；`--quiet` 关闭。

其他命令：

- `demo`：`generate_demo(out_dir, seed)` → `load_dataset(out_dir)` → `analyze` → `write_report`（同一条管线）；`--no-report` 止于数据生成。
- `inspect`：加载 → 日期范围 → 会话类型 / 消息类型 / warnings；`--json` 只输出一个稳定 JSON 对象，不混文字。
- `export`：加载 →（可选 `--anonymize`）→ `write_interchange(dataset, out_dir)`。
- `doctor`：Python / jieba / 时区数据 / 核心模块 / 报告接口 / 模板 / ECharts / `wechat4` 可选依赖 / 可写性；失败退出码 1。

### 6.1 自动识别顺序（`detect_format`）

| 输入 | 判定 |
| --- | --- |
| 目录含 `db_storage`、账号目录或 `xwechat_files` 根的（含 Backup 形态）| `wechat4` |
| `manifest.json` 的 `format` 含 `weanalyse`，或同时有 `messages.csv` + `conversations.csv` | `weanalyse` |
| 含 `MM.sqlite`，或 SQLite 里有 `Chat_*` / `Friend` 表 | `legacy-ios` |
| JSON 顶层像 `conversation` + `messages` 或 `conversations` | `wda-json` |
| CSV 表头像 `conversation_id,...,text` | `weanalyse` |
| CSV 表头像 WeChatMsg（`StrContent` / `内容`、`IsSender` / `发送人` 等）| `wechatmsg-csv` |
| 其余 | `unknown` → 可操作的 `SourceError`（提示 `--format` 与支持格式）|

zip 走同样的判定（在压缩包条目上做，不要求先解压）。

## 7. 分析口径（与 `methodology.notes` 一一对应）

所有日期 / 小时 / 星期按 `--timezone`（默认 `Asia/Shanghai`，`zoneinfo`）分桶；**周一 = 0，周日 = 6**。
**系统消息不进入任何时间 / 关系 / 内容统计**，只计入 `system_messages` 与 `all_messages`；统计窗口例外：取全部消息（含系统）的最早 / 最晚本地自然日。

| 指标 | 定义 |
| --- | --- |
| `total_messages` | `kind != "system"` 的消息数；`all_messages = total + system_messages` |
| `sent` / `received` / `unknown_direction` | `is_self is True` / `is False` / `is None` 的非系统消息数；`sent_ratio = sent / total` |
| `days` / `active_days` | 窗口自然日跨度（含端点）；有 ≥ 1 条非系统消息的自然日数（含群聊与机器人）；`sent_active_days` / `received_active_days` 另记本人发出 / 收到活跃日；`active_days_ratio = active_days / days` |
| `avg_per_day` / `avg_per_active_day` | `total_messages / days`；`total_messages / active_days` |
| `late_night_messages` | 本地小时 ∈ **[0, 5]**（00:00–05:59）的全部保留会话非系统消息，不等于本人发言；`late_night_sent` / `received` / `unknown` 拆方向；`late_night_ratio = late_night / total` |
| `media_messages` | `kind != "text"` 的非系统消息（含链接、转账等，报告展示为“非文字消息”）；`media_ratio` 分母为 `total_messages` |
| `text_messages` / `total_text_chars` / `avg_text_length` | 文字消息条数、`sum(len(text))`、按 Python `len` 平均 |
| `peak_day` | `daily[].total` 最大的一天，**并列取更早**；`{date,count}` |
| `longest_streak` | 最长连续活跃日段，**并列取更早**；`{start,end,days}` |
| `relations.longest_chat_streak` | 只在好友会话中统计最长连续聊天自然日段；当天有 ≥1 条非系统消息即连续，不要求双方当天都发言；含联系人、起止日期、天数与段内消息数 |
| `busiest_hour` / `busiest_weekday` | 对应分桶 `total` 最大者，**并列取更早**；星期标签在 `busiest_weekday_label` |
| `top_contacts` | 只取 `friend`，不把 `unknown` 冒充联系人；按 `messages` 降序、并列按名称；≤ `top_n`；`share` 分母 `total_messages`；未分类会话数由 `unknown_conversations` 单列 |
| `top_groups` | 只取 `group`；字段同上 + `participants`（可识别的不同 sender 数，含「我」）+ `self_share` + 最多 5 位已知发言人的 `top_speakers_share` + 可选 `unknown_sender_messages` |
| `group_speakers` | 按消息量 Top 3 群，各 top 8 已知发言人（含「我」）；未知发送者合并计数但不占个人名次；`share` 分母 = 该群非系统消息数 |
| `content.types` | 非系统消息按 `kind` 计数，count 降序（并列按 `MESSAGE_KINDS` 顺序）；`share` 分母 `total_messages` |
| `top_words` | `text.py`：jieba 分词（缺 jieba 正则降级并 warning）；过滤长度 < 2、纯数字、纯 ASCII 标点、URL、方括号表情、停用词（含单字中文）；≤ `max_words`；`share` 分母 `word_tokens_total` |
| `conversation_sessions` | 全部会话按相邻非系统消息 >6 小时切段；段消息量与首末观察跨度给出中位数/P90，另记单消息片段与消息最多的片段；首末跨度不是持续聊天时长 |
| `self_text` / `self_top_words` | 只用本人文字计算字符数分布、含 ? / ？ 的消息和常用词；与包含所有保留会话的 `top_words` 分开，问号不作语义判断 |
| `small_counts` / `quick_responses` | 字面“哈”连发、最长表情连发、生成日同月同日、全部单聊 ≤10 秒方向切换；不作情绪或关系推断 |
| `top_emojis` | 从**文字消息** text 中提取 `\[[^\[\]\s]{1,8}\]` 方括号表情，top 10 |
| `top_stickers` | sticker 消息 text 的描述（过滤占位词），top 10；`sticker_count` 为 sticker 总数 |
| `conversations` | 全量会话，按消息量降序（含 official / unknown）|

补充深读：`time.yearly` 按自然年汇总消息、收发、活跃日、本人发言日与深夜；`relations.contact_insights` 对消息量前 20 的 friend 做会话段、响应分布、段消息量/跨度和双向消息片段统计。超过 6 小时无消息才切段，首个观察片段左删失，同秒反向切换不计 0 秒响应；双向片段占比不是回复率。`quick_responses` 覆盖全部单聊且不受 top_n 限制。方向或类型筛选删除基线时，工作台同时关闭 `contact_insights`、`conversation_sessions`、`quick_responses` 与 `sticker_streak`。

**会话计数口径**：`summary.conversations` 与 `conversations` 只包含**至少有 1 条非系统消息**的会话（系统消息不进关系统计）；`weanalyse inspect` 的 `conversations` 则按全部消息统计。如果数据集含有只出现系统消息的会话，inspect 的会话数可能大于 payload；这是口径差，不是丢数据。

**高光（`highlights`，最多 7 张，有数据才生成）**：`peak-day`（消息最多的一天，说明是日均的几倍 + 当天最活跃会话）、`golden-hour`（消息最多的一小时）、
`top-contact`（最常聊天的人）、`longest-chat-streak`（最长连续聊天的人）、`longest-streak`（最长连续消息活跃）、`top-word`（年度或统计期热词）、`top-emoji`（最常用的表情）。
每张卡的 `body` 只引用真实数字；不出现心理 / 人格 / 因果判断。

**匿名化口径**：按出现顺序稳定映射（好友 / 群聊 / 公众号各自编号；非自己发言人按会话内出现顺序 → 成员 01…；`我` / `系统` 保留）；
原名（长度 ≥ 2、非保留词、非纯数字 —— 纯数字名字仅在结构化字段替换，避免误伤警告里的计数）在 text 与 warnings 中同步替换；
`conversation_id` → `anon-<kind>-NN`；`meta.source.path` / `note` 清空；非文本 payload 超过 800 字符时只保留前 200 字符再替换；输入 Dataset 不被修改。
`--anonymize` 时 `analyze` 会把「成员 / 好友 / 群聊 / 公众号 / 未知会话」加入词频停用词（`_ANON_LABEL_WORDS`），避免代号词污染热词榜。
**文本派生指标会变**：替换正文名字后 `avg_text_length`、`total_text_chars`、`word_tokens_total`、top_words 与 top-word 高亮会变化（真实样本仅用于验证，不公开精确词频或个人内容指标）；结构性 `summary` 字段、`time` 的数值和关系名次数字保持不变，`conversation_sessions.most_active.conversation` 随匿名化变为代号。
**它不做的事**：不去识别手机号、地址、正文中的其它可识别信息（分享前仍需人工检查）。

**舍入与边界**：所有比例、平均值 `round(..., 4)`；分母为 0 → `0.0`；不产生 NaN / Inf；无效时间戳被跳过并 warning；
`unknown_direction` 的消息计入总数与时间分桶，但不计入 sent/received，并写入 warnings；词频失败 / 缺 jieba 只 warning 不崩溃。

## 8. 报告渲染

### 8.1 章节结构

| 区块 | 渲染内容 | 数据 |
| --- | --- | --- |
| 封面（`#cover`）| 标题、统计窗口、一句话总结、4 个关键数字、按月年轮图 | `meta`、`summary`、`time.monthly` |
| 高光（`#highlights`）| 「统计高光」最多 7 张卡 | `highlights` |
| 01 总览（`#overview`）| 8 KPI + 月度趋势（柱 + 线、可缩放）| `summary`、`time.monthly` |
| 02 时间（`#time`）| 日历热力图、星期×小时热力、24 小时、星期分布、连续活跃 Top 3 | `time.*`、`summary` |
| 03 关系（`#relations`）| Top 联系人、Top 群聊、Top 3 群发言人榜、会话构成 | `relations.*` |
| 04 内容（`#content`）| 类型环图、词云 + 词频条、方括号表情、贴纸 | `content.*` |
| 05 方法与隐私（`#method`）| 10 条口径、数据来源、隐私声明、warnings、署名 | `methodology`、`meta`、`warnings` |

### 8.2 渲染管线与安全

- **服务端一次拼接**：`render_report(payload)` 读取 `template.html` / `report.css` / `report.js` / `echarts.min.js`，替换占位符；不依赖 Jinja / Node / 浏览器构建。
- **数据注入**：`<script type="application/json" id="weanalyse-data">`；`_json_for_script` 将 `& < > U+2028 U+2029` 转成 `\uXXXX`，防 `</script>` 提前闭合；
  所有来自数据的 HTML 文本由 Python `_esc()` 转义；JS 用 `textContent` / DOM API 写入，不用 `innerHTML`。
- **缺失容错**：`_sanitize` 深度拷贝并把 NaN/Inf 变 `null`；空数组 / 缺失字段有兜底；`highlights` 为空隐藏区块；无 ECharts 时显示空态。
- **图表**：5 张 ECharts 6.1.0（月度、星期×小时、24h、星期、类型环图）+ 自写 DOM/SVG（年轮、日历热力、词云）；每图有可读标题、说明、tooltip、`aria-label`，空数据不渲染。
- **响应式与打印**：≥ 360px 可读；移动端日历可横向滑动；`@media print` 隐藏导航 / 按钮并重排图表；`beforeprint` / `afterprint` 触发 resize；`prefers-reduced-motion` 关闭动效。
- **交互与可访问性**：跳正文链接、锚点导航、阅读进度条、打印 / PDF 按钮；键盘可聚焦、focus-visible；`noscript` 提示正文仍可读。
- **离线保证**：CSS / JS / payload / ECharts 全部内联；不引用 CDN、字体、图片；`examples/screenshots/final/demo-verification.json` 记录仅有 `file://…report.html` 一个请求。

## 9. 性能与安全

### 9.1 性能设计与实测

- **一次加载、单遍聚合**：`Dataset` 用 `slots=True` 的 `Message`；分析用 `Counter` / list 单遍扫描，无逐条 SQL、无 pandas、无 N+1 查询。
- **不把消息正文塞进报告**：payload 只含聚合结果、Top 词 / 表情 / 会话等摘要；demo 报告约 1.3 MB，其中 1.1 MB 是内联 ECharts。
- **wechat4 按需读**：`--from/--to` 下推到 SQL（`create_time >= ? AND create_time <= ?`）；先用分片 `TimeStamp` 提示跳过不可能命中的分片；每次 `fetchmany(2000)` 批量读。
  不给日期时可能扫描多年的全量历史，所以文档建议分年。若 `wechatauto` 私有 SQL 接口漂移，降级为 `get_messages` 分页并 warning。
- **匿名化**：名字替换用字符 trie 单遍最长匹配（`_build_trie` / `_scrub_text`）而不是为每个会话编译一个大正则；在大规模本机数据上避免几百秒级开销。
- **demo 实测（QA 复验，2026-12-23）**：`weanalyse demo --seed 2025`（干净目录）端到端 **5.96 s**（复测 5.39 s；早期 4.87 s），峰值 RSS 99.8 MB；generate 0.78 s + load 0.22 s + analyze 1.44–2.43 s + write 0.02 s；26,180 条，HTML 1,325,679 bytes。目标 < 10 s 通过。
- **wechat4 本机规模样本**：`inspect`、raw report 与 `--anonymize` 均完成过性能和内存验收；公开文档只保留合成 Demo 的可复现基准，不保留真实样本的账号、消息分布与精确个人统计。
- **规模目标**：3 万条纯 Python 分析 ≤ 3 s（demo 分析 1.44–2.43 s）；10 万条可接受（未实测）；报告大小只随聚合量增长，不随原始消息数线性增长。

### 9.2 安全清单

| 面 | 措施 |
| --- | --- |
| SQLite（legacy）| `file:…?mode=ro` 只读连接，每库一次连接；`PRAGMA table_info` 适配；表名仅接受 `^Chat_[0-9a-fA-F]{32}$` 且来自 `sqlite_master`；标识符转义；值查询参数化 |
| SQLite（wechat4）| 只读第三方解密的 workdir 副本；只查 `Msg_%` 表；`create_time` 用参数绑定；`quote_identifier` 转义表名；不写原库 |
| zip | 只允许 `.sqlite/.sqlite3/.db/.json/.csv/.txt`；拒绝绝对路径与 `..` 穿越；忽略 `__MACOSX`；单文件 ≤ 512 MB、总大小 ≤ 1 GB |
| XML / 文本 | 不 eval、不加载外部实体；用正则 / 安全辅助函数抽 `fromusername` 等字段；异常输入落 warning 或 `other` |
| 报告 HTML | 服务端 `_esc`；JSON 中 `< > &` 与行分隔符转义；JS 用 `textContent`；`textarea` / script 注入测试覆盖 |
| 外部请求 | 报告不加载任何远程资源；无遥测；无自动更新；`--open` 只打开本地文件 |
| 异常 | 适配层边界统一转 `SourceError`（中文 + 下一步）；`--debug` 才显示 traceback；Ctrl+C → 130 |
| 隐私 | `--anonymize` 稳定替换；`conversation_id` 换成 `anon-*`；`meta.source.path` / `note` 清空；非文本 payload 截短；报告声明数据来源与边界 |
| 可选依赖 | `wechat4` 仅懒导入；缺包给 `pip install -e ".[wechat4]"` 提示；不把 `wechatauto` 变成基础依赖 |

### 9.3 已知边界 / 风险

- **WDA JSON schema 无正式文档**：字段来自 2026-12-23 对上游源码的核对；按「能取到就用 + 未知类型 → other + warnings」处理，未来可能漂移。仓库只保留结论和上游链接，不再分发无许可证的源码快照。
- **CSV 收发方向是启发式**：新版中文列没有 `IsSender` 时用发送人推断；无法判断 → `is_self=None` + warning，不伪造。
- **legacy 类型数字随微信版本变化**：未知数字按内容特征兜底，再不行 `other` 并 warning。
- **wechat4 只覆盖 Windows + 已登录的本机微信 4.x**：依赖第三方库的私有接口；首次需微信运行以取密钥；版本升级可能失效；不读媒体。
- **没有做的能力**：跨账号合并、撤回率、未回复、地理词频、人格/情绪判断、媒体播放、增量数据库、远程同步。
- **匿名化不等于脱敏**：正文中的手机号、地址、可识别细节不会被算法识别；分享前人工检查。

## 10. 扩展一个新的数据源

以新增 `foo` 适配器为例（预计只改 5 个文件）：

1. **写适配器** `src/weanalyse/sources/foo.py`：
   - 导出 `load_foo(path, *, source_path=None, start=None, end=None, timezone="Asia/Shanghai") -> Dataset`（不需要读时过滤可忽略 start/end）；
   - 把原始格式映射到 `Message`（`kind` 用 `normalize_message_kind` 或显式映射，未知 → `other`）；
   - 不抛裸异常；坏行 → `Dataset.warnings`；无法继续 → `SourceError(原因, 下一步)`；
   - 返回 `make_dataset(...)`（按 timestamp 排序）；只读，不写源文件；最好把纯转换函数单独暴露以便单测。
2. **接入 `sources/__init__.py`**：`SUPPORTED_FORMATS`、`FORMAT_LABELS`、`_dispatch()`、`detect_format()` 的 `_detect_*` 分支（目录 / 文件 / zip 三处都要考虑）。
3. **改 `cli.py`**：`FORMAT_CHOICES`（`--format` 帮助会自动跟随）与相关帮助文案；`weanalyse --help` 的格式列表。
4. **可选依赖**：若依赖第三方包，加到 `pyproject.toml` 的 `[project.optional-dependencies]` 并在适配器里懒导入，缺包 → 安装提示。
5. **测试**：`tests/test_sources_foo.py`：纯函数、真实小 fixture / tmp_path、畸形输入、空数据、时间过滤、自动识别。
6. **文档**：`docs/data-sources.md` 加路线与列名；本文的格式表与模块职责补一行；`CONTRACT.md` 与数据格式约定同步（如需）。

**硬性约定**：`timestamp` 用 epoch 秒；`conversation_id` 在同一源内稳定；`conversation_name` / `sender` 不为空；时间顺序升序；不引入网络调用；
不从文件名 / 路径推断出未经数据支持的结论。读取阶段过滤是加分项，不是必须（`filter_dataset` 会兜底）。

## 11. 与 WeAnalyse 1.0 的对比

| 维度 | 1.0（2019–2020，已归档）| 2.0（2026）|
| --- | --- | --- |
| 数据入口 | iTunes → iTools → 手工取 `MM.sqlite`（假设明文；现代 iOS 路径过时）| 5 个适配器：本机微信 4.x、WDA JSON、WeChatMsg CSV、WIF、旧 iOS `MM.sqlite`；自动识别 |
| 代码规模 / 结构 | 15 个 py / 2,730 行 / 68 函数 / 0 类；SimpleMode 与 ExpertMode 两份复制（21 个同名函数）| 单包分层 `models → sources → analytics → report → cli`；`src` 约 1 万行（含 CSS/JS 模板，未计 ECharts 与 tests）|
| 数据模型 | 无：每个函数自己查 SQL、自己猜发送者 | `Message / Dataset` 契约 + `AnalyticsPayload`（`schema_version=1`）+ WIF |
| 配置 | 日期 `2019-01-01` 写死、21 个唯一 `Chat_<md5>` id、49 处字面量、手写 special/custom 群名单 | 0 硬编码；`--from/--to/--timezone/--top/--max-words/--title/--anonymize`；类型只由 `@chatroom` / `gh_` / 联系人表推断 |
| 依赖 | numpy、pandas、matplotlib、lxml、pyecharts==0.5.11、pyecharts-snapshot (PhantomJS)、PyMySQL…（1.0 的 `run.bat` 每次 upgrade）| 运行期只 `jieba`；ECharts 6.1.0 本地内联；`dev` 仅 pytest/ruff；`wechat4` 可选 |
| 展示 | 29 个分散的 HTML/TXT/PDF；`pyecharts 0.5.11` 的 62 处 `is_*` 旧参数；无统一入口、无移动端、无打印 | 1 个自包含 HTML 年度特刊：封面 → 6 高光 → 4 篇章 → 方法；ECharts 6.1.0 + 自写热力/词云；响应式/打印/a11y |
| 性能 | 每条查询新开连接 + N+1 全表扫描；逐行 INSERT；逐表反复枚举 | 一次加载、单遍 Counter 聚合；26,180 条 demo 分析 2.52 s；wechat4 SQL 下推按年读 |
| 正确性 | 20 处 `1970-01-02`、日期 `<=` 00:00 截断、`time.mktime` 本地时区、空数据崩 | 含端点本地日过滤 + `zoneinfo`；无 NaN/Inf；空数据 / 缺类型 / 缺字段有中文错误或 warning；确定性 tie-break |
| 安全 | 43 行 SQL 拼接、可写连接、`eval` 式 XML 正则、无转义 | 只读 URI、参数化、表名白名单、zip 防穿越与大小上限、HTML/JSON 转义、`textContent` |
| 测试 / CI | 0 测试、0 类型、无 CI | pytest（含 5 源 + 口径 + 报告注入 + CLI e2e + demo + wechat4 fake DB）；Ubuntu/Windows × 3.11/3.13 CI + ruff + demo 冒烟 |
| 隐私 | 输出原文 TXT、无匿名化 | 全本地、无遥测、报告零外链；`--anonymize` 稳定映射；方法 / 隐私章节 |
| 功能取舍 | 维度堆叠：撤回率、未回复、地理词频、MySQL 专家模式 | 只留可解释的「时间 / 关系 / 内容」；删不可靠指标，理由见 [migration.md](./migration.md) |

## 12. 关键决策记录（ADR 摘要）

### D1 · 不在项目内做解密；`wechat4` 是可选的第三方只读适配器

**背景**：用户要求直接解析本机微信数据；Windows 微信 4.x 的 `db_storage` 是 SQLCipher 4 加密 SQLite。社区工具（WDA 等）已解决解密/导出；
PyWxDump 因律师函删库（2025-10-20）说明「内置解密/密钥提取」有现实合规与维护风险。**决定**：基础包不包含解密代码、不读微信进程内存；
新增 `wechat4` extra，通过 `wechatauto-replica` 的 `WeChatDB` 读取；WeAnalyse 只查询它解密后的 workdir 副本；缺包缺省不影响其他 4 源。
**代价**：Windows-only、依赖第三方私有接口、首次需微信运行。**缓解**：懒导入、错误提示、降级 warning、WDA JSON 作为稳定备选。

### D2 · 数据契约先行，三层只通过数据耦合

`Message / Dataset`（models）→ `AnalyticsPayload`（analytics）→ HTML（report）。适配器是唯一知道原始 schema 的层。
这使一个 26,000 条 demo 与一份 200 万条的真实微信库走完全相同的分析 / 渲染代码，也让单测可以只构造 `Dataset`。

### D3 · 用 WIF 取代 MySQL 专家模式

1.0 的 ExpertMode 复制了整套分析逻辑并先 `DROP TABLE` 进 MySQL；2.0 以 `manifest.json + 2 CSV` 的 WIF 承接「留档 / 复用 / 匿名 / 二次分析」，
无需数据库服务、无口令、可 diff、可 zip。

### D4 · 一份叙事报告，不做几十个散落 HTML

29 个文件没有统一阅读顺序。2.0 按「总览 → 时间 → 关系 → 内容 → 方法」组织报告，用最多 7 张卡片展示消息峰值、活跃时段、连续聊天、连续活跃和高频内容等描述性统计。

### D5 · 用 ECharts 6.1.0 本地内联，不用 pyecharts 0.5.11 / Node / CDN

pyecharts 0.5.11 是 2018 年的 API（62 处 `is_*` 参数），依赖 PhantomJS 快照；ECharts 6.1.0 为 2026-05-19 最新，Apache-2.0。
本地 `echarts.min.js` 随包分发（1,121,883 bytes，原样保留许可头），报告因此可 `file://` 离线打开；日历/词云用自写 DOM/SVG，避免额外库。

### D6 · 时间一律显式：含端点、按 IANA 时区、窗口取数据自身

1.0 把 `2019-01-01` 写死、`<=` 截到 00:00、还用本机 `mktime`；2.0 用 `--from/--to`（含端点）、`--timezone`（默认 Asia/Shanghai）、`zoneinfo`，
`wechat4` 更把同一区间下推到 SQL。没有日期时取数据实际的 min/max，不猜「今年」。

### D7 · 只做可复核的描述性统计，不做人格 / 情绪判断

竞品 wechat-analyzer 的 MBTI / 大五 / 关系健康度无法证实；本项目的 6 张高光只复述真实数字，并逐条写入 `methodology.notes`。
1.0 的「未回复」「撤回率」「地理词频」等口径脆弱、易误读，故不移植。

### D8 · 默认本地、默认不联网；匿名化是一键而非默认

报告不发起任何网络请求；`--anonymize` 稳定映射（同名同 label），并同步替换正文中已知名字。默认关闭是因为匿名会损失可读性；
分享前由用户显式选择。文档明确它不识别正文里的手机号等 PII。

### D9 · 旧版归档，不复用实现；`demo` 是产品资产

旧代码移入 `archive/legacy-2019/`（含 `run-2019.bat`、原始 README），不再维护；功能按目标重写。`weanalyse demo` 既提供零数据体验，
又是确定性（seed）的端到端冒烟测试，CI 也跑它。

### D10 · 运行期只依赖 `jieba`，其余都是可选的

标准库完成 CLI、SQLite、CSV/JSON、渲染、zip；`jieba` 是唯一必需第三方（词频可降级）；`pytest`/`ruff`/Playwright 只在 dev；
`wechatauto-replica` 只在 `[wechat4]`。没有 lock 文件不等于不可复现：`pyproject` 的 requires-python 与 extras 明确，CI 双平台双 Python 验证。

## 13. 未决问题与后续方向

- 现无「回复速度 / 对话展开」等需要消息配对的指标；如要做，必须先定义口径与误读风险。
- 多账号合并、跨年对比（payload 已保留 `meta.period` 与 `time.monthly`，但报告模板当前只讲一段窗口）。
- `wechat4` 仅 Windows；macOS 走 WDA JSON。第三方接口漂移时可能需要跟进 `wechatauto-replica`。
- 匿名化可进一步增强（手机号 / 邮箱 / 数字串识别），但需避免把统计数字误替换。
- 真实 210 万条数据的全量读取、QA 浏览器验收数据、性能与 lint 记录，见 [docs/qa-report.md](./qa-report.md)。
