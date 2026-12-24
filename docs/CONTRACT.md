# WeAnalyse 2.0 · 实现契约（v1）

> 所有工作线共同遵守。接口先定、实现后补；若发现契约不合理，先在共享任务板/消息里提出，由 Lead 统一改本文件。
> 目标与验收见 [GOALS.md](./GOALS.md)。

## 0. 目录与所有权

```
src/weanalyse/
  __init__.py          Lead     版本号：__version__ = "2.1.0"
  models.py            Lead     Message / SourceInfo / Dataset / 常量 / 日期过滤
  sources/             data     4 个适配器 + detect_format + load_dataset + write_interchange
  demo.py              data     合成演示数据（legacy-ios 结构）
  analytics.py         analytics  analyze(dataset, ...) -> payload
  text.py              analytics  分词 / 停用词 / 词频
  anonymize.py         analytics  匿名化 Dataset
  report/              ui        template + assets + render_report / write_report
  cli.py, __main__.py  cli      argparse CLI + 退出码
  report/assets/       ui        echarts.min.js（本地副本，Apache-2.0）
pyproject.toml         cli      （Lead 初审）
tests/                各自        各自模块的 tests/test_*.py
docs/                 research / docs / lead
examples/             data / ui / qa
```

不跨所有权写文件；需要修改别人文件时先发消息说明。测试写入自己的测试文件，不要修改别人测试。

## 1. 核心模型（weanalyse.models，Lead 提供）

```python
MESSAGE_KINDS = ("text","image","voice","video","sticker","link","location","card",
                 "call","file","transfer","redpacket","quote","applet","system","other")
MESSAGE_KIND_LABELS = {"text":"文字", "image":"图片", ... "system":"系统", "other":"其他"}
CONVERSATION_KINDS = ("friend","group","official","unknown")
CONVERSATION_KIND_LABELS = {"friend":"好友","group":"群聊","official":"公众号","unknown":"未知"}

@dataclass(slots=True)
class Message:
    timestamp: int                # Unix epoch 秒（UTC 绝对值；展示时按时区分桶）
    conversation_id: str          # 在同一数据源内稳定
    conversation_name: str        # 展示名（联系人备注 / 群名 / 公众号名；缺失时用 id）
    conversation_kind: str        # friend | group | official | unknown
    is_self: bool | None          # True=我发出；False=对方；None=无法判断（system 用 None）
    sender: str                   # 展示名；自己固定为 "我"；系统消息为 "系统"
    kind: str                     # MESSAGE_KINDS 之一（未知一律归 "other"）
    text: str                     # 文本内容；非文本类型可留一句摘要；system 保留原文

@dataclass(slots=True)
class SourceInfo:
    format: str                   # legacy-ios | wda-json | wechatmsg-csv | weanalyse
    path: str                     # 原始输入路径（str）
    label: str                    # 中文可读来源，如 "iOS 旧版备份 · MM.sqlite"
    note: str = ""

@dataclass
class Dataset:
    messages: list[Message]
    source: SourceInfo
    warnings: list[str] = field(default_factory=list)
```

- 所有 adapter 必须返回按 timestamp 升序排列的 Dataset。
- conversation_name 不允许为空串：无名字时填 "未命名会话" 或 id 的短形式。
- sender 不允许空串：未知填 "未知"，自己填 "我"，system 填 "系统"。
- conversation_kind 只能是四者之一；无法判断用 "unknown"。
- weanalyse.models 还提供（Lead 实现）：
  - parse_date(s) -> datetime.date；
  - filter_dataset(dataset, start=None, end=None, timezone="Asia/Shanghai") -> Dataset（start/end 为含端点的 "YYYY-MM-DD"；基于该时区的自然日）；
  - dataset_date_range(dataset, timezone) -> tuple[date, date] | None。

## 2. 数据源适配层（weanalyse.sources，data 负责）

```python
class SourceError(Exception): ...          # 用户可读的中文信息，CLI 直接打印

def detect_format(path: str | Path) -> str:   # "legacy-ios" | "wda-json" | "wechatmsg-csv" | "weanalyse" | "wechat4" | "unknown"
def load_dataset(path: str | Path, *, format: str = "auto", start=None, end=None, timezone: str = "Asia/Shanghai") -> Dataset
def write_interchange(dataset: Dataset, out_dir: str | Path) -> Path
```

load_dataset 必须：format="auto" 时调用 detect_format；不支持/空数据/坏文件抛 SourceError（含下一步建议）；
不抛裸 sqlite3 / KeyError 给用户；跳过坏行时写入 Dataset.warnings（如「跳过 3 条无法解析的消息」）。
支持 .zip（WDA 导出的 zip、或包含 CSV/JSON 的 zip）与目录；zip 解压到临时目录或内存读取，不用要求用户手工解压。

### 2.1 legacy-ios（旧版 iOS：MM.sqlite + WCDB_Contact.sqlite）
- 输入：目录（含两文件）、MM.sqlite 文件路径。联系人在同目录 WCDB_Contact.sqlite；没有也可工作（name=wxid，kind=unknown）。
- 表：MM.sqlite 中 Chat_<32位hex> 消息表；每表列至少含 Type, CreateTime, Message, Des（可多列）。用 PRAGMA table_info 适配。
- 联系人：WCDB_Contact.sqlite 的 Friend 表，userName → md5 hex → Chat_<md5>；dbContactRemark 为旧版 protobuf 风格 blob（见旧代码 basicTool.GetName：blob[1] 是长度，blob[2:2+len] 为 UTF-8 名称）。务必兼容 None / str / bytes，解析失败时回退到 userName。不要再硬编码旧代码里的 special/custom 名单。
- 分类：wxid 含 @chatroom → group；以 gh_ 开头 → official；否则 friend；查不到联系人 → unknown（name 用表 id 或 "未知联系人"）。
- 发送者：
  - Des == 0 → 我（is_self=True, sender="我"）；
  - Type in (10000, 10002, 1000) → kind="system"，is_self=None；内容含「撤回」/「recalled a message」时 text="撤回消息" 也可；其它保留文本；
  - 群聊收到的消息：Message 常以 <msg>…fromusername="…"，或 wxid_xxx:\n内容 形式。优先解析 fromusername（双引号或单引号），否则按第一个 : 切出发送者；把 wxid 映射成联系人备注（找不到就原样）；文本保留冒号后的内容（对非文本可保留原始 XML/摘要）。
  - 单聊收到的消息：is_self=False，sender = 会话名。
- 类型映射（旧数字 → 归一化 kind）：1→text, 3→image, 34→voice, 42→card, 43→video, 62→video, 47→sticker, 48→location, 49→link, 50→call, 10000/10002/1000→system；未知数字→用内容特征（含 <img→image，含 md5=→sticker，<appmsg→link，<voip→call，<location→location），再不行→other。
- 对 Message 中 <msg> 的 XML 不要用危险解析；正则/ElementTree 均可。要防止表名注入：只接受 ^Chat_[0-9a-fA-F]{32}$（或至少只引用 sqlite_master 里查到的真实表名，用双引号转义）。
- 只读打开 (file:...?mode=ro)。每个数据库只开一次连接（性能）。
- 已知限制写 warnings/docstring：旧 iOS 数据的消息类型数字会随版本变化；无法解析的类型归 other。

### 2.2 wda-json（WeChatDataAnalysis 的聊天 JSON 导出；当前主力现代来源）
- 输入：单个 messages.json / .json、装多个 JSON 的目录、或包含它们的 .zip。
- 顶层形如：{"schemaVersion":1, "conversation":{"username":"...","displayName":"...","isGroup":true}, "messages":[{...}]}。
- 每条消息字段（能取到就用）：createTime (epoch s) 或 createTimeText（YYYY-MM-DD HH:MM:SS，无时区时按请求的分析时区）；isSent；senderDisplayName / senderUsername；renderType；type；content；title；emojiMd5 等。
- renderType → kind：text→text, image→image, voice→voice, video→video, emoji→sticker, link→link, location→location, card→card, call→call, file→file, transfer→transfer, redpacket→redpacket, quote→quote, applet/miniProgram→applet, chatHistory→other, system→system，其余 other / 根据中文标题兜底。
- isSent → is_self；自己 sender 统一 "我"；群聊里他人用 senderDisplayName 或 senderUsername；单聊他人用 conversation displayName（若无 senderDisplayName）；system → sender "系统"、is_self None。
- 会话 kind：conversation.isGroup → group；username 以 gh_ 开头 → official；username 含 @chatroom → group；否则 friend。
- 也兼容顶层是 {"conversations":[{...}, ...]} 的聚合 JSON（若字段长得像就支持；不确定可跳过并 warning）。

### 2.3 wechatmsg-csv（WeChatMsg / MemoTrace 的 CSV 导出）
- 输入：目录下多个 *.csv（每文件一个会话）或单个 CSV / 含 CSV 的 zip。
- 兼容两代列名（大小写不敏感、去 BOM/空白）：
  - 新版中文：消息ID, 类型, 发送人, 时间, 内容, 备注, 昵称, 更多信息
  - 旧版英文：localId, TalkerId, Type, SubType, IsSender, CreateTime, Status, StrContent, StrTime, Remark, NickName, Sender（以及别名 StrTalker, Date, Timestamp, is_sender）
- 归一化：IsSender 1/true → is_self；旧版 CreateTime 可能 epoch 秒/毫秒/字符串；StrTime/时间是 YYYY-MM-DD HH:MM:SS；StrContent/内容 → text；类型：数字按 iOS 映射，中文标签（文本→text、图片→image、表情包→sticker、语音→voice、视频→video、文件→file、位置分享→location、分享链接→link、引用消息→quote、转账→transfer、红包→redpacket、系统消息→system、音视频通话→call、小程序→applet、名片→card，…）做模糊匹配。
- 会话名 = 文件名（去扩展名）或 TalkerId 映射；kind：若 TalkerId 含 @chatroom → group；否则 friend；无法确定时 unknown。
- is_self 无法从新版中文列直接判断：
  - 若 发送人（或 Sender）等于 "我" → is_self True；
  - 若 IsSender 存在 → 直接使用；
  - 否则：把 发送人 与同一文件会话名相同的当对方；跨单聊文件出现、且不等于任何文件名/备注的发送人名 → 识别为「我」（取出现频次最高者，写入 warning 说明推断依据）；
  - 仍无法判断 → is_self=None，并 warning「无法判断收发方向：请在导出中保留 IsSender 列或使用 WDA JSON」。
- 日期解析支持 YYYY-MM-DD HH:MM:SS / YYYY/MM/DD HH:MM:SS / 纯 epoch；adapter 接收 timezone，naive 文本时间显式附加该时区，不依赖运行机器；ISO 文本自带偏移时保留偏移。

### 2.4 weanalyse 交换格式（WIF）
write_interchange(dataset, out_dir) 写：
- manifest.json: {"format":"weanalyse-interchange","version":1,"exported_at":"ISO","generator":"weanalyse 2.0.0","count":N,"source":{...}}
- conversations.csv: conversation_id,conversation_name,conversation_kind
- messages.csv: timestamp,conversation_id,is_self,sender,kind,text（is_self：1/0/空；utf-8-sig；csv 模块正确转义换行）
读：支持上述目录、zip、以及单文件 messages.csv（需含 conversation_name 等可选列或 conversations.csv）。detect_format 认 manifest.json 的 format。
另支持内联形态：单个 CSV 含 timestamp,conversation_id,conversation_name,conversation_kind,is_self,sender,kind,text 也归为 weanalyse。


### 2.6 wechat4（当前电脑微信 4.x 本机数据库直读，可选；2026-12-23 用户补充需求）

- **背景**：用户要求直接解析当前电脑的微信数据。实测本机 Backup 只有 RMFH 备份元数据
  （roam_device_info.dat / alt_name.dat / backup.attr，Media 为空），没有 ChatPackage；
  WeChat 4.x 的备份包由手机端密钥加密，PC 端不可直接还原。同账号 `db_storage` 是运行中的
  WeChat 4.x SQLCipher 4 数据库，可通过第三方只读读取组件 `wechatauto-replica`（import wechatauto）
  的 WeChatDB 直接读取。公开契约不保留真实账号、精确消息量或个人时间跨度。
- **依赖**：只在加载 wechat4 时懒导入 `wechatauto`；pyproject `optional-dependencies` 增加
  `wechat4 = ["wechatauto-replica>=1.3.0.13"]`。缺失时抛 SourceError，附安装提示（`pip install -e ".[wechat4]"`）。
  不在项目里内置解密/密钥算法，不写微信进程内存（WeChatDB 自身以 ReadProcessMemory 取密钥）。
- **输入路径归一化**：接受（a）`xwechat_files` 根，（b）账号目录（`wxid_..._xxxx` 含 `db_storage`），
  （c）`db_storage` 目录，（d）`xwechat_files\Backup\<wxid>`。d → 在 `xwechat_files` 下找同前缀账号目录（如
  `wxid_example_account_59c9`），warning 说明「Backup 是 RMFH 加密元数据，不能直接解析；已改用同账号 db_storage」；
  找不到 → SourceError 告知备份包无法解析及可用路径。
- **读取**：`WeChatDB(db_dir=<xwechat_files根>, account=<账号目录名>)`（给根时可让它自动选）；`chats = db.list_message_chats()`
  → `[{md5, username, name, message_count}]`。**不要**无条件 load 全量历史：用 WeChatDB 已解密的 workdir 库
  （`db.workdir` 下 `message__message_*.db`，plain sqlite）直接查询：每张 `Msg_%` 表
  `SELECT local_id, local_type, server_id, real_sender_id, create_time, message_content, packed_info_data, sort_seq FROM ... WHERE create_time BETWEEN ? AND ?`。
  用 `db._name2id_map(conn)` 按分片解析 `real_sender_id → username`；`sender_username == db.wxid` → is_self。
  `message_content` 可能 zstd 压缩（`WCDB_CT_message_content==4`）→ 用 `row_factory=sqlite3.Row` +
  `db._export_row(row, MSG_TYPE_NAMES)` 拿 friendly content（MSG_TYPE_NAMES 从 `wechatauto.db` 导入）；
  若这些私有接口在未来版本失效，降级为 `db.get_messages(user, limit, offset)` 分页（记 warning）。
- **时间过滤**：`load_dataset` 增加可选 `start=None, end=None, timezone="Asia/Shanghai"` 参数（Lead 已改签名约定；
  其他 adapter 忽略后由 CLI 仍可 filter_dataset；wechat4 在 SQL 中直接 `create_time BETWEEN` 过滤）。CLI `report`
  与 `inspect` 要把 `--from/--to/--timezone` 传给 load_dataset。
- **类型映射（local_type → kind）**：1 text, 3 image, 34 voice, 43 video, 47/11000 sticker, 48 location, 50 call,
  10000 system, 42 card, 66 card, 49 link；244813135921 quote；21474836529/292057776177/12884901937/4294967345/
  326417514545/17179869233 link；141733920817/154618822705 applet；25769803825 file；8589934592049 transfer；
  8594229559345 redpacket；219043332145 video；其余（含 34359738417、227633266737、81604378673、266287972401 等）
  → other（可再用 content 的 <appmsg>/<img 等特征）。列出 type_code 分布便于确认。
- **发送者/内容**：4.x 群聊他人文本 content 常带前缀 `<sender_username>:\n正文`（如 `wxid_...:\n...` 或别名 id）。
  → 文本要去掉前缀、保留正文；sender 优先用分片 Name2Id 解析的 username → `db.get_nickname(username)`（或
  `db._nickname_index()` 的 remark-or-nick）；解析不到再退回前缀。单聊他人 sender=会话名；self="我"；system="系统"。
- **会话**：name 用 chats.name（缺省 db.get_nickname(username)）；kind：username 含 @chatroom→group、gh_→official、否则 friend；
  conversation_id=username。全部消息按 timestamp 升序（create_time 同值时可用 (shard, local_id)）。
- **warnings**：说明数据来自本机数据库直读（会话数、消息数）、Backup 回退、未知类型数、私有接口降级。
- **测试**（不依赖真实 wechatauto）：把行归一化拆成 pure 函数（如 `normalize_wechat4_row`）做单测；构造一个小 sqlite
  快照（chats/messages 结构）或注入 fake WeChatDB 验证路径归一化、过滤、sender 前缀剥离、类型映射、is_self；
  无 wechatauto 时用 monkeypatch 触发 SourceError 文案；加检测测试（tmp 目录含 db_storage → detect wechat4）。
- **CLI**：`--format` choices 增加 `wechat4`；`--from/--to` 用于读取阶段过滤；文档说明需 `pip install -e ".[wechat4]"`。
- **真实验收**（Lead/QA）：对 `xwechat_files` 执行带年度窗口的 `inspect`、raw `report` 与 `--anonymize`；真实数据报告只放 `outputs/`，不入库。命令示例统一使用 `D:\path\to\xwechat_files`，不记录真实账号路径。

### 2.5 demo.py（data 负责）
```python
def generate_demo(out_dir: str | Path, *, seed: int = 2025) -> Path
```
- 生成 legacy-ios 结构：MM.sqlite（多个 Chat_<md5> 表）+ WCDB_Contact.sqlite（Friend 表，dbContactRemark 用旧版 blob 编码），必须可被本项目的 legacy-ios adapter 读取，且旧版 basicTool.GetName 的字节布局（blob[1]=长度, blob[2:2+len]）也能读。
- 规模：2025-01-01 → 2025-12-31，约 22,000–30,000 条非系统消息 + 少量系统消息；≥ 18 个好友、≥ 5 个群聊、≥ 2 个公众号（可选）；所有名字为虚构中文名。
- 分布需覆盖以下测试场景：工作日/周末差异、节假日/年末高峰、有 1 个明显 peak day（≥ 300 条）、连续 streak、22–23 点消息峰值、0–5 点深夜消息、Top 联系人明显、群聊 Top 发言人、≥ 40 个可读中文词与方括号表情（[捂脸]、[强]、[玫瑰] 等高频），消息类型覆盖 text/image/sticker/voice/video/link/location/call/transfer/system/quote 等。
- 确定性：同 seed 同数据。生成 < 10 秒。print 简要统计并返回 out_dir。可暴露可选参数（days / scale 等）。
- 不写其它文件到 out_dir 之外。

## 3. 分析引擎（weanalyse.analytics，analytics 负责）

```python
class AnalyticsError(ValueError): ...
def analyze(dataset: Dataset, *, timezone: str = "Asia/Shanghai", title: str = "我的微信数据报告",
            top_n: int = 10, max_words: int = 60, generated_at: str | None = None,
            anonymized: bool = False) -> dict
```
- 空数据集 / 无有效日期 → 抛 AnalyticsError（中文可读）。
- generated_at 默认 datetime.now().astimezone().isoformat(timespec="seconds")（测试可传固定值）。
- 返回 JSON 可序列化 dict：json.dumps(..., ensure_ascii=False, allow_nan=False) 必须通过；float 保留 4 位小数，禁止 NaN/Inf。
- 全部时长/星期/小时按 timezone（zoneinfo.ZoneInfo）分桶。周几：0=周一 … 6=周日。
- 口径（必须与 methodology.notes 一致）：
  - non_system = kind != "system"；total_messages = len(non_system)；sent = is_self is True；received = is_self is False；unknown_direction = is_self is None；system_messages = len(messages) - len(non_system)；all_messages = len(messages)。
  - window = 数据的自然日跨度（含端点，按 tz）；days = (end-start).days + 1；active_days = 有 ≥1 条 non_system 的自然日数；active_days_ratio = active_days/days。
  - late_night = 小时 ∈ [0,5]（00:00–05:59）的 non_system；late_night_ratio = late_night/total_messages。
  - media_messages = kind ∉ {text} 的 non_system；media_ratio；text_messages = kind==text；avg_text_length = 平均 len(text)（text 消息，按 Python len）；total_text_chars = sum。
  - peak_day：daily 最大 total 的日期（并列取更早）；longest_streak：活跃日最长连续段（并列取更早）。
  - relations.longest_chat_streak：只在 friend 会话的非系统消息中按本地自然日计算连续活跃；某天有 ≥1 条即连续，不要求双方当天都发言；先取全局最长，并列取开始更早，再按时间排序消息流中的会话首次出现顺序决胜（匿名化前后结果一致）。
  - busiest_hour / busiest_weekday：total 最大（并列取更早）。
  - share 分母统一是 total_messages（除非另注明）。词频 share 分母是 word_tokens_total。
  - 群聊成员排行分母 = 该群 non_system 消息总数，含“我”。
- 返回结构（字段全部必须存在；可增不可减）：

```jsonc
{
  "schema_version": 1,
  "meta": {
    "title": "我的微信数据报告",
    "generator": "WeAnalyse 2.0.0",
    "generated_at": "2026-12-23T15:00:00+08:00",
    "timezone": "Asia/Shanghai",
    "source": {"format":"legacy-ios", "label":"iOS 旧版备份", "note":""},
    "period": {"start":"2025-01-01","end":"2025-12-31","days":365,"active_days":280,"label":"2025 年"},
    "anonymized": false,
    "privacy": "本报告完全在本地生成……"
  },
  "summary": {
    "total_messages": 0, "sent": 0, "received": 0, "unknown_direction": 0,
    "sent_ratio": 0.0, "system_messages": 0, "all_messages": 0,
    "active_days": 0, "sent_active_days": 0, "received_active_days": 0,
    "days": 0, "active_days_ratio": 0.0,
    "conversations": 0, "friends": 0, "groups": 0, "official": 0, "unknown_conversations": 0,
    "avg_per_day": 0.0, "avg_per_active_day": 0.0,
    "text_messages": 0, "avg_text_length": 0.0, "total_text_chars": 0,
    "media_messages": 0, "media_ratio": 0.0,
    "late_night_messages": 0, "late_night_sent": 0, "late_night_received": 0,
    "late_night_unknown": 0, "late_night_ratio": 0.0,
    "busiest_hour": 0, "busiest_weekday": 0, "busiest_weekday_label": "周一",
    "peak_day": {"date":"2025-05-20","count":380},
    "longest_streak": {"start":"2025-03-01","end":"2025-03-21","days":21}
  },
  "highlights": [
    {"id":"peak-day","kicker":"消息最多的一天","title":"5 月 20 日","value":"380 条",
     "body":"……","tone":"coral"}
  ],
  "time": {
    "daily": [{"date":"2025-01-01","total":0,"sent":0,"received":0}],
    "monthly": [{"month":"2025-01","total":0,"sent":0,"received":0}],
    "yearly": [{"year":2025,"total":0,"sent":0,"received":0,"unknown_direction":0,
                "active_days":0,"sent_active_days":0,"late_night_messages":0,"late_night_sent":0}],
    "hourly": [{"hour":0,"total":0,"sent":0,"received":0}],
    "weekday": [{"weekday":0,"label":"周一","total":0,"sent":0,"received":0}],
    "hour_weekday": [[0,0,0]],  // 7 行 × 24 列：hour_weekday[weekday 0=周一][hour 0..23]
    "conversation_sessions": {"gap_seconds":21600,"count":0,
      "messages_per_session":{"samples":0,"median_messages":null,"p90_messages":null},
      "span":{"samples":0,"median_seconds":null,"p90_seconds":null},
      "single_message_sessions":0,"single_message_session_share":0.0,
      "most_active":{"conversation":"林夏","kind":"friend","messages":0,"sent":0,"received":0,
        "start_timestamp":0,"end_timestamp":0,"start":"2025-01-01T08:00:00+08:00",
        "end":"2025-01-01T08:00:00+08:00","span_seconds":0,"left_censored":true}}
  },
  "relations": {
    "longest_chat_streak": {"name":"林夏","kind":"friend","conversation_id":"chat_f1",
      "start":"2025-03-01","end":"2025-03-21","days":21,"messages":380},
    "top_contacts": [{"name":"林夏","messages":0,"sent":0,"received":0,"share":0.0,
                       "active_days":0,"last_active":"2025-12-30"}],
    "top_groups": [{"name":"大学室友群","messages":0,"sent":0,"received":0,"share":0.0,
                     "active_days":0,"last_active":"2025-12-30","participants":8,
                     "self_share":0.0,"top_speakers_count":5,"top_speakers_share":0.0}],
    "group_speakers": [{"conversation":"大学室友群","total":0,
                        "speakers":[{"name":"我","messages":0,"share":0.0}]}],
    "contact_insights": [{"name":"林夏","messages":0,"sessions":0,"left_censored_sessions":0,
                        "self_initiated_sessions":0,"other_initiated_sessions":0,"unknown_initiated_sessions":0,
                        "self_initiation_share":0.0,"ambiguous_order_switches":0,
                        "self_response":{"samples":0,"median_seconds":null,"p90_seconds":null},
                         "other_response":{"samples":0,"median_seconds":null,"p90_seconds":null},
                         "messages_per_session":{"samples":0,"median_messages":null,"p90_messages":null},
                         "session_span":{"samples":0,"median_seconds":null,"p90_seconds":null},
                         "two_sided_sessions":0,"two_sided_session_share":0.0}],
    "group_overview":{"groups":0,"groups_with_self_messages":0,"self_participation_share":0.0},
    "quick_responses":{"threshold_seconds":10,
      "self":{"samples":0,"within_threshold":0,"share":0.0},
      "other":{"samples":0,"within_threshold":0,"share":0.0}}
  },
  "content": {
    "types": [{"kind":"text","label":"文字","count":0,"share":0.0}],
    "top_words": [{"word":"哈哈","count":0,"share":0.0}],
    "word_tokens_total": 0,
    "word_method": "jieba",
    "top_emojis": [{"name":"[捂脸]","count":0}],
    "top_stickers": [{"name":"…","count":0}],
    "sticker_count": 0,
    "self_text":{"messages":0,"length":{"samples":0,"median_characters":null,"p90_characters":null},
                 "question_messages":0,"question_share":0.0},
    "other_text":{"messages":0,"length":{"samples":0,"median_characters":null,"p90_characters":null},
                  "question_messages":0,"question_share":0.0},
    "self_top_words":[{"word":"哈哈","count":0,"share":0.0}],
    "self_word_tokens_total":0,"self_word_method":"jieba",
    "small_counts":{
      "laughter":{"self":{"characters":0,"messages":0,"runs":0,"longest_run":0,
                          "common_runs":[{"length":2,"count":0}]},
                  "other":{"characters":0,"messages":0,"runs":0,"longest_run":0,"common_runs":[]}},
      "sticker_streak":{"conversation":"林夏","kind":"friend","messages":0,"sent":0,"received":0,
        "start_timestamp":0,"end_timestamp":0,"start":"2025-01-01T08:00:00+08:00",
        "end":"2025-01-01T08:00:00+08:00","span_seconds":0,"reader_range_unambiguous":true},
      "same_calendar_day":{"month":12,"day":24,"years_with_messages":0,"messages":0,
        "peak_year":2025,"peak_year_messages":0}}
  },
  "conversations": [{"name":"林夏","kind":"friend","messages":0,"sent":0,"received":0,
                      "share":0.0,"active_days":0,"last_active":"2025-12-30"}],
  "methodology": {"notes": ["……"]},
  "warnings": ["……"]
}
```

- highlights 生成规则（有数据才生成，否则跳过；tone ∈ coral|jade|gold|ink|sky）：
  - peak-day：kicker 消息最多的一天，title 日期（如 5 月 20 日），value "380 条"；body 说明是日均的几倍、当天最多的会话。
  - golden-hour：kicker 消息最多的一小时，title "21:00 – 22:00"，value "N 条"；body 占比。
  - top-contact：kicker 最常聊天的人，title 名字，value "N 条"；body 占全部消息份额。
  - longest-chat-streak：最长连续聊天的人，展示联系人、连续天数、起止日期和段内非系统消息数。
  - longest-streak：kicker 最长连续消息活跃，title "18 天"，value "3 月 1 日 – 3 月 18 日"；body 一句描述。
  - top-word：kicker 年度热词或统计期热词，title "「哈哈」"，value "N 次"；body 来自文字的 X%，并注明语料含保留会话中的他人与群聊消息。
  - top-emoji：kicker 最常用的表情，title "[捂脸]"，value "N 次"；body。
  - body 全部根据真实数字生成，不得出现无依据的心理/人格判断。
- top_contacts 只取 kind 为 friend 的；top_groups 只取 group；group_speakers 取 top 3 群（按 messages）各 top 8 已知发言人，未知发送者单列且不占个人名次；top_contacts/top_groups 长度 ≤ top_n；conversations 全量。
- conversation_sessions 对全部会话按相邻非系统消息 >6 小时切段；span 仅为首末观察跨度。contact_insights 另含段消息量、跨度和双向片段；quick_responses 对全部单聊统计 ≤10 秒的方向切换。方向或类型筛选时工作台关闭会话段、响应配对和 sticker_streak。群聊 self_share、top_speakers_share 与 group_overview 的分母均包含未知方向，不代表关系或群地位。
- top_words 使用 weanalyse.text（jieba 优先；过滤：长度 < 2、纯数字、纯 ASCII 标点、URL、停用词、单字中文）；返回 ≤ max_words 个；token 化失败要 warning 而不是崩溃。
- self_top_words 仅使用本人文字；self_text/other_text 给出字符数中位数/P90；question_messages 只匹配 ? / ？ 字符，不作语义提问判断。
- small_counts.laughter 只匹配连续“哈”字符；sticker_streak 的相邻非系统消息均为 sticker 且间隔 ≤6 小时，同秒有其他重叠表情段时 reader_range_unambiguous=false 并禁链；same_calendar_day 按报告生成日的月日汇总。均不作情绪、关系或纪念日推断。
- top_emojis 从 text 中提取 \[[^\[\]\s]{1,8}\] 形式的方括号表情（微信表情名），top 10；top_stickers 从 sticker 消息的 text 中取描述（无描述可跳过），top 10。
- anonymize.py：anonymize_dataset(dataset) -> Dataset：按出现顺序稳定映射：好友 → 好友 01、好友 02…；群 → 群聊 01…；公众号 → 公众号 01…；非自己 sender → 按会话内出现顺序 成员 01…（或全局 联系人 01，docstring 写明；需保证不出现原名残片）。self sender 仍为 "我"，system 仍为 "系统"。conversation_id 可保留（不展示）；meta.anonymized 由 CLI 在 payload 里置 true（analyze 增加参数 anonymized: bool = False）。
- 性能目标：3 万条 ≤ 3 秒（纯 Python 实现；用 Counter/list 而非逐条 SQL）；10 万条合理。

## 4. 报告渲染（weanalyse.report，ui 负责）

```python
def render_report(payload: dict) -> str: ...
def write_report(payload: dict, out_path: str | Path) -> Path: ...
```
- render_report 返回完整自包含 HTML 字符串：CSS/JS/数据/ECharts 全部内联；不得有 http(s):// 资源加载（除文本中的链接说明）；无网络请求；不依赖构建工具。
- write_report 写入 UTF-8 文件并返回 Path（创建父目录）。
- 输入是第 3 节的 payload（可能被手改）：对缺失/空数组要有兜底，不允许 JS 报错；空 highlights 时隐藏区块。
- 结构建议（可按设计优化，但都需覆盖）：
  1. 封面 / Hero：报告标题、meta.period.label、一句话总结（由 summary 生成）、关键数字、导航。
  2. 总览：KPI 卡（总消息、发出/接收、活跃天数、日均、文字字数、深夜占比…）、月度趋势图。
  3. 时间：日历热力图（GitHub 风格）、星期×小时热力图、24 小时分布、最长连续活跃。
  4. 关系：Top 联系人、Top 群聊 + 群内发言人榜。
  5. 内容：消息类型环图、Top 词云/词频条、Top 表情。
  6. 方法与隐私：methodology.notes、source、meta.privacy、warnings；--anonymize 提示；WeAnalyse 2.0 署名。
- 设计语言："时光档案 / 编辑年刊"（暖纸底 + 墨色 + 朱红/玉绿/金），中文衬线展示字体（系统字体栈），清晰层级、留白、细线、柔和动效；不要通用后台仪表盘。
- 响应式（≥ 360px 可读）；打印样式（隐藏导航/按钮、避免图表截断）；prefers-reduced-motion；键盘可用的锚点导航。
- 图表：ECharts 6.1.0（下载 echarts.min.js 放 report/assets/echarts.min.js，保留 Apache-2.0 头 + docs/third-party.md 注明）；可用纯 CSS/SVG 的图表也可（日历热力、词云）。每图必须：可读标题/说明、悬浮 tooltip、无数据时不渲染、aria-label 或等价描述。
- JS 里 payload 内嵌：<script type="application/json" id="weanalyse-data">…</script>（必须转义 </script> 与 <!--，防止聊天文本注入破坏 HTML；所有用户文本用 textContent 写入，不用 innerHTML）。
- 报告要有"分享/打印"按钮（window.print()）与隐私声明；不需要网络。
- 验收：Playwright（已安装）用系统 Chrome 截图（1440×900、390×844）；控制台 0 error；报告可离线打开 (file://)。截图放 examples/screenshots/（ui 先出自己的，qa 最终可覆盖）。

## 5. CLI（weanalyse.cli，cli 负责）

```
weanalyse --help / --version
weanalyse demo [--out DIR] [--report FILE] [--seed N] [--open]
weanalyse report SOURCE [--format auto] [--from YYYY-MM-DD] [--to YYYY-MM-DD]
                 [--out FILE] [--title TEXT] [--top N] [--max-words N]
                 [--timezone Asia/Shanghai] [--anonymize] [--save-json FILE] [--open] [--quiet]
weanalyse inspect SOURCE [--format auto] [--json]
weanalyse export SOURCE --out DIR [--format auto] [--anonymize]
weanalyse doctor
```
- 用 argparse（click 不是运行期必需依赖）；pyproject 的 dependencies 只有 jieba。
- demo：生成演示数据到默认 ./demo-data（= generate_demo），随后用同一分析/渲染管线生成报告到默认 ./demo-report.html。--report 可改；--no-report 可跳过。输出中文进度。返回 0。
- report：load_dataset → 可选时间过滤（filter_dataset）→ 可选匿名化 → analyze → write_report；默认 --out outputs/report.html；打印友好摘要与报告绝对路径；--open 用 webbrowser.open；--save-json 保存 payload（utf-8）。
- inspect：打印源格式、消息数、日期范围、会话数/类型、类型分布、warnings；--json 输出机器可读 dict（至少 format, path, messages, conversations, start, end, warnings）。
- export：write_interchange；可选匿名化。
- doctor：Python 版本、jieba 能否 import、当前目录可写、报告模板/ECharts 资源存在性 → 中文清单 + 退出码。
- 错误：SourceError/AnalyticsError/FileNotFoundError → 打印「错误：…」+ 建议，exit 1（不要 traceback）；--debug 可显示 traceback。Ctrl+C → exit 130。
- Windows 控制台编码：确保中文正常（sys.stdout.reconfigure 或不输出奇怪字符）。不写死绝对路径。
- python -m weanalyse 必须等价于 weanalyse。
- pyproject [project.scripts] weanalyse = "weanalyse.cli:main"；packages.find where=["src"]；package-data 包含 report 模板/资源。

## 6. 测试与验收（各人 + qa）

- 测试框架 pytest（已装）。pytest 在仓库根执行全绿。
- 各自负责自己模块的 tests/test_*.py；不依赖网络；临时目录用 tmp_path。
- 必须覆盖的用例（最低）：
  - models.filter_dataset 边界（含端点、空、非法日期）。
  - legacy-ios：用 demo 数据加载断言数量 > 0、名字/群/类型正确；构造畸形（缺表、缺列、坏时间）不崩溃。
  - wda-json：构造一条会话 JSON / zip，断言 isSent、renderType、sender、内容。
  - wechatmsg-csv：旧英文列 + 新中文列，is_self 推断、时间解析。
  - WIF round-trip：write → load 一致（除 source 元信息）。
  - analytics：小手工数据集精确验证 sent/received、active_days、hour/weekday、streak、peak_day、type 汇总、匿名化。
  - report：必含 <!doctype html>、weanalyse-data、echarts；</script> 注入不破页面；空 highlights 不崩。
  - CLI：--help、demo 到临时目录、report 端到端退出码 0、错误输入退出码 1 + 中文信息。
- QA（qa 负责）：真实运行 weanalyse demo，Playwright 截图、控制台错误、离线（拦截网络请求断言无请求）、移动端视口、性能计时；写 docs/qa-report.md 与最终截图；发现 bug 先报对应 owner 修，再复验。

## 7. 协作约定

- 任务板：team_task_list 找自己的任务 → team_task_get → team_task_update(action="claim", expected_revision=…) → 完成后 complete。
- 先读 docs/GOALS.md、本文件、src/weanalyse/models.py。
- 每完成一个可验收里程碑，给 Lead 发 send_message（一句话 + 改了哪些文件 + 怎么验证）。
- 不要 git commit / 改 remote / 删别人的文件；旧代码归档由 Lead 做。
- 不要用真实个人聊天数据；测试/demo 用合成数据。
- 文档语言：中文为主，代码标识/CLI 英文。
- 完成前自检：python -m pytest tests/test_<yours>.py；报告改动要真开浏览器确认（ui）。
