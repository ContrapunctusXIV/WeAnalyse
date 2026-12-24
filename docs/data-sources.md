# 从微信聊天记录到 WeAnalyse 报告：2025–2026 数据源指南

> 适用版本：WeAnalyse 2.1.0 · 最后更新：**2026-12-24**
> 这份指南回答一件事：**怎样把自己的微信聊天记录，变成 WeAnalyse 能读的文件。**
> 配套：[research.md](./research.md)（为什么这样设计）、[CONTRACT.md](./CONTRACT.md)（五种格式的权威定义）。
> **2026-12-23 更新**：新增“直接读本机微信 4.x”（`wechat4`，见 1.5 节）——Windows 微信 4.x 的**首选**；有导出文件或直读不可用时用 `wda-json`（见 2 节）。

## 0. 先选路（一分钟决策表）

| 你的情况 | 推荐路线 | 交给 WeAnalyse 的格式名 | 跳到 |
|---|---|---|---|
| Windows 电脑上正登录着微信 4.x（**2026-12-23 起首选**） | **直接读本机微信 4.x**：装可选依赖 `.[wechat4]`，一条命令出报告 | `wechat4` | `1.5` |
| 想留一份可分享的 JSON 导出；或直读在本机不可用 | WeChatDataAnalysis 导出 **JSON** | `wda-json` | `2` |
| 已经有 WeChatMsg / MemoTrace 导出的 CSV；或还在用微信 3.x | 直接整理 CSV；不要用 4.x 去套旧流程 | `wechatmsg-csv` | `3` |
| 只有 iPhone / Android，且电脑上没有微信记录 | **用微信官方“聊天记录迁移”迁到 Windows 电脑的微信 4.x**，再走第 1.5 节（或第 2 节） | `wechat4` / `wda-json` | `1.5`、`2`、`6` |
| 手里有 2019 年前后的旧 `MM.sqlite` + `WCDB_Contact.sqlite` | 直接交给 WeAnalyse（不需要解密） | `legacy-ios` | `4` |
| macOS 微信 4.x | WeChatDataAnalysis 的 macOS 版导出 JSON（`wechat4` 直读目前只支持 Windows） | `wda-json` | `2` |
| 已经有 WeAnalyse 的交换目录，或想匿名后分享 | `weanalyse export` / `weanalyse report` | `weanalyse` | `5` |
| 只是想先看看报告长啥样 | `weanalyse demo`（合成数据，不碰真实记录） | （不需要真实数据） | — |

**三条原则，先读再动手**

1. **只处理你本人的数据**（或已取得明确授权的数据）。聊天记录里有对方的名字与发言，属于他人的个人信息；不要分析、上传、分享别人的聊天记录。
2. **WeAnalyse 不自研解密，也不提供密钥提取教程**。默认的 4 类**文件**适配器只读你已导出的文件；可选的 `wechat4` 本机直读通过第三方 `wechatauto-replica` 完成（它在本机已登录的微信进程内存中取密钥并解密工作副本），WeAnalyse 只查询与统计。是否安装这个可选依赖由你决定；不登录、不上传、不写回。
3. **所有处理都在你本机**。WeAnalyse 不发网络请求、没有遥测；报告是单个离线 HTML。分享前请用 `--anonymize`（把联系人/群名/发言人稳定匿名化）。

---

## 1. 五种输入格式速查（与 CONTRACT `2` 完全一致）

| 格式名（`--format` 取值） | 什么时候用 | 接受什么路径 | 关键前提 |
|---|---|---|---|
| `wechat4` | **首选（2026-12-23 起）**：本机已登录的 Windows 微信 4.x | `xwechat_files` 根、账号目录、`db_storage`，或 `Backup\<wxid>`（自动转同账号） | 微信 4.x 已登录；已 `pip install -e ".[wechat4]"`；Windows + 64 位 Python |
| `wda-json` | 有导出文件时：Windows/macOS 微信 4.x | WeChatDataAnalysis 导出的 `.zip`、解压后的目录、单个 `messages.json` | 导出的 JSON；顶层含 `conversation` 与 `messages` |
| `wechatmsg-csv` | 已有 WeChatMsg / MemoTrace CSV | 目录（多个 `*.csv`，一个会话一个文件）、单个 CSV、含 CSV 的 zip | 旧英文列或新中文列 |
| `legacy-ios` | 旧 iOS 备份数据 | 含 `MM.sqlite` + `WCDB_Contact.sqlite` 的目录，或 `MM.sqlite` 文件 | 旧版 `Chat_<32位hex>` 表结构 |
| `weanalyse` | WeAnalyse 自己的标准交换格式（WIF） | `manifest.json` + `conversations.csv` + `messages.csv` 目录、其 zip、或内联单 CSV | 由 `weanalyse export` 生成（或手工按列名制作） |

> 不指定 `--format` 时默认 `auto` 自动识别（含 `db_storage` 的目录 → `wechat4`；`manifest.json` 的 `weanalyse-interchange` → `weanalyse`；含 `Chat_` 表的 SQLite → `legacy-ios`；JSON `conversation`+`messages` → `wda-json`；CSV 列名 → `wechatmsg-csv`）。识别不准时再显式指定，例如：
> `weanalyse inspect "D:\exports\old-backup" --format legacy-ios`

**常用命令（PowerShell，路径有空格/中文请加引号）**

~~~powershell
weanalyse doctor                                  # 先做环境自检
weanalyse inspect "D:\WeChatData\xwechat_files" --from 2026-01-01 --to 2026-12-31   # 首选：本机直读（需 .[wechat4]）
weanalyse report  "D:\WeChatData\xwechat_files" --from 2026-01-01 --to 2026-12-31 --out outputs\wechat4-2026-report.html --anonymize
weanalyse inspect "D:\exports\我的导出.zip"       # 看格式、条数、日期、类型、warnings
weanalyse report  "D:\exports\我的导出.zip" --from 2025-01-01 --to 2025-12-31 --out 年度报告.html --open
weanalyse report  "D:\exports\我的导出.zip" --anonymize --out 匿名版.html
weanalyse export  "D:\exports\我的导出.zip" --out D:\exports\wif --anonymize
weanalyse demo                                    # 没有真实数据时先体验：demo-data/ + demo-report.html
~~~

---

## 1.5 首选路线：直接读本机微信 4.x（`wechat4`，2026-12-23 新增）

适用：**Windows 电脑上正登录着你自己账号的微信 4.x**（本地库直读；2026-12-23 实测的是 WeChat 4.2.1.11）。不必先导出 JSON，也不需要 WeChatDataAnalysis。

### 1.5.1 前提

- Windows 10/11 + 微信 4.x 已登录。**首次读取时请保持微信运行**：第三方 `wechatauto-replica` 要从**你自己已登录的微信进程**内存里读取 SQLCipher 密钥并解密工作副本（之后用本地缓存）；重新登录/换账号后密钥会变，库会自动重取。**只用于本人账号**。
- **64 位 Python**（32 位 Python 读不了 64 位微信进程内存）。请用与微信相同的 Windows 用户运行；权限不足时看第 9 节。
- 安装可选依赖（在 WeAnalyse 仓库根目录）：
  ~~~powershell
  pip install -e ".[wechat4]"
  ~~~
  等价于 `wechatauto-replica>=1.3.0.13`。它只在加载 `wechat4` 时被懒导入；**不装它，其余 4 种格式照常可用**。离线装不上 → 直接走第 2 节的 WDA JSON。
- 建议先备份整个 `xwechat_files`，并留出磁盘：实测库有 210 万条、13 个消息分片，首次解密/建 workdir 需要一些时间。**不要**手动改微信目录里的文件。

### 1.5.2 路径怎么给

`weanalyse inspect` / `report` 的 `SOURCE` 可以是：

| 你给的路径 | 行为 |
|---|---|
| `D:\WeChatData\xwechat_files`（`xwechat_files` 根） | 自动选账号（多账号时建议用下一行，避免选错） |
| `D:\WeChatData\xwechat_files\<wxid>_<后缀>`（账号目录，含 `db_storage`） | **推荐**：多账号时明确指定 |
| `...\db_storage` | 直接按这个账号读 |
| `...\xwechat_files\Backup\<wxid>` | 只当“线索”：在 `xwechat_files` 下找同前缀账号的 `db_storage` 并写 warning；找不到会报错，说明 Backup 不能直接解析 |

**关于 `Backup` 路径（常见误解）**：`xwechat_files\Backup\<wxid>\` 里只有 **3 个 RMFH 元数据文件**（`roam_device_info.dat`、`alt_name.dat`、`backup.attr`）和空的 `Media` 目录，**没有 ChatPackage**。WeChat 4.x 的备份是**手机端密钥**加密的，PC 端不能直接还原；**不要把 Backup 目录当数据库**。真正的数据在同账号的 `...\<wxid>_<后缀>\db_storage\` 里。

### 1.5.3 命令（PowerShell）

~~~powershell
# 先确认能读到：格式应为 wechat4，且条数/日期合理
weanalyse inspect "D:\WeChatData\xwechat_files" --from 2026-01-01 --to 2026-12-31

# 出 2026 年度报告（真实数据报告放 outputs/，不要入库）
weanalyse report "D:\WeChatData\xwechat_files" --from 2026-01-01 --to 2026-12-31 ^
  --out "outputs\wechat4-2026-report.html" --save-json "outputs\wechat4-2026.json" --anonymize
~~~

- `--from` / `--to`（含端点）在**读取阶段**就用于 SQL 的 `create_time BETWEEN`，请按需要带年份范围，避免无条件扫描多年全量历史。`report` 与 `inspect` 都支持（CONTRACT `2.6`）。
- 自动识别不稳时加 `--format wechat4`。
- 想读全部历史：不传 `--from/--to`（较慢但可行）；或分年多次跑。
- 需要匿名版就加 `--anonymize`；`--save-json` 保存 payload；`--open` 生成后打开。
- **本机验证边界**：已在 Windows 微信 4.x 与 wechatauto-replica 1.3.0.13 组合上完成只读验证；公开文档不保留真实账号、消息规模或个人时间跨度。你的结果以当次 `inspect` 为准。

### 1.5.4 它到底读了什么 / 没做什么

- 读：本机 `db_storage` 的 `message_*.db` 消息（经 `wechatauto` 解密到 workdir 的明文 SQLite）、会话与联系人显示名；按 `--from/--to` 过滤。
- 不读/不写：不下载图片/语音/视频等媒体；不发送消息；不改微信数据；不联网；不上传。
- 隐私：只读**你自己已登录**的账号；数据留在本机；报告/JSON 落你指定的 `outputs/`。分享前用 `--anonymize`，并检查词频里的敏感词（正文不会自动匿名）。
- WeAnalyse **没有**自研解密算法：密钥读取与解密由 `wechatauto-replica` 完成（它用 `ReadProcessMemory` 从微信进程读密钥）。只在本人电脑、本人微信登录态下使用；换人/换账号 = 不要用。

### 1.5.5 什么时候改走第 2 节的 WDA JSON

- 你的 Python 是 32 位 / 装不上可选依赖 / 非 Windows（`wechat4` 直读目前仅 Windows）；
- 微信刚升级，第三方库暂未适配（报密钥/解析错误）；
- 你想留一份**可留档、可复用的 JSON 导出**，或需要媒体/朋友圈等 WDA 的其它功能。

两条路线都行：`wechat4` 省去导出步骤，`wda-json` 更稳定、可留档。**先试 1.5 节；不行再 2 节。**


---

## 2. 路线 B：Windows 微信 4.x → WeChatDataAnalysis → JSON（`wda-json`）

适用：Windows 10/11 上登录了**你自己**的微信 4.x，想把 2025 年（或任意区间）变成报告。
WeChatDataAnalysis（下文简称 WDA）是目前最活跃的微信 4.x 本地读取/导出/年度总结工具（4,749 stars，2026-12-23 仍有提交；<https://github.com/LifeArchiveProject/WeChatDataAnalysis>，访问 2026-12-23）。

### 2.1 前提与准备

- **只在本人电脑、本人账号上做**。WDA 的 README 也写明“仅用于解密您自己的微信数据”。
- 微信 4.x 的数据在 `xwechat_files` 下（例如 `C:\Users\<你>\Documents\xwechat_files\<wxid>_<数字>\db_storage\`）。4.1 起数据目录可能被改到自定义盘符，以微信“设置 → 文件管理”里显示的位置为准。
- 这些数据库是 SQLCipher 加密的 SQLite；**WDA 会在它自己的流程里处理读取/解密**。WeAnalyse 不需要、也不接受你提供密钥，更不会教你提取密钥。
- 建议先备份（把整个 `xwechat_files` 复制一份，或至少知晓原始数据位置），并留出足够的磁盘空间。
- 装 WDA：打开其 **Releases 页面**（<https://github.com/LifeArchiveProject/WeChatDataAnalysis/releases/latest>，访问 2026-12-23），按页面下载 Windows 安装包（`Setup.exe`）安装并启动。**版本可能随时更新，以页面为准**；2026-12-23 时仓库处于 v2.10.2（2026-12-16 升版）。
- 如果 WDA 提示需要重启微信 / 授权 / 管理权限等：按它界面里的引导做。这是 WDA 的权限，不是 WeAnalyse 的。

### 2.2 在 WDA 里导出聊天 JSON（按 2026-12 版界面）

1. 启动 WDA，按它的引导选择/打开**你自己的账号**，等聊天记录可以浏览（能打开“聊天记录”页）。
2. 打开任意一个会话，点会话顶部的 **“导出聊天记录”** 按钮（或从导出入口进入），会打开 **“导出聊天记录”** 面板。
3. **会话范围**：
   - 想分析全年 → 下拉选 **“全部”**（也可选“群聊”“单聊”），再点 **“全选结果”**；
   - 想先小样本试 → 选 **“当前会话”** 或搜索名称勾选几个会话。
4. **格式与内容**：在“文件格式”里选 **JSON**。消息类型保持默认（全选）；如果你只导出“文本”，消息类型分布和媒体占比会不完整，**建议保持全部类型**。
   - 导出时间范围可选“全部时间”，或填“开始时间/结束时间”。**建议“全部时间”，让 WeAnalyse 用 `--from/--to` 过滤**（这样原始导出可复用）。
   - 不需要图片/媒体文件的话，可关闭“下载远程缩略图”等选项以加快导出；WeAnalyse 只读文字字段，不读媒体文件。
5. **保存目录**：选一个空目录（例如 `D:\wa-export`）。**保存模式选“ZIP 全量”** 最省事；也可以选“增量目录”（把整个目录交给 WeAnalyse 也行）。
6. 点 **“开始导出”**，等“导出已完成”。记下 ZIP 的路径。
7. **不要把 ZIP 只留在微信的临时目录里**；如果之后还想复用，移到你方便找到的位置。

> 界面文案会随 WDA 版本变化（例如按钮叫“开始导出”还是“开始更新”取决于 ZIP/目录模式）。以你当前界面为准：**会话范围 = 全部；文件格式 = JSON；保存目录 = 你找得到的地方**。

### 2.3 导出的 ZIP 长什么样（便于确认导出成功）

WDA 的 JSON 导出常见结构（来自其源码，字段以 `messages.json` 内的为准）：

~~~
我的导出.zip
├── manifest.json                   # schemaVersion、exportedAt、format:"json"、filters、stats
├── report.json
└── conversations/
    └── <会话目录>/
        └── messages.json           # 顶层：schemaVersion / conversation{username, displayName, isGroup} / messages[]
~~~

`messages.json` 的每条消息大致是：

~~~json
{
  "id": "message_0.db:Msg_ab12...:123",
  "localId": 123,
  "serverId": "...",
  "createTime": 1735689600,
  "createTimeText": "2025-01-01 08:00:00",
  "renderType": "text",
  "isSent": true,
  "senderUsername": "wxid_xxx",
  "senderDisplayName": "某个好友",
  "content": "新年快乐",
  "title": "",
  "isGroup": false
}
~~~

- `isSent` 直接就是“是不是我发的”；比自己根据昵称猜更可靠。
- `renderType` 决定消息类型（`text` / `image` / `voice` / `video` / `emoji` / `link` / `location` / `quote` / `transfer` / `voip` / `system` …）。
- WDA 自己会给出复合 `id`（`db_stem:table_name:local_id`）：因为 4.x 的消息库分片、`localId` 在各分片会重复。WeAnalyse 按它来做稳定归属，不把 `localId` 当唯一键。
- **可以直接把整个 ZIP 交给 WeAnalyse**：`weanalyse inspect 我的导出.zip` → `weanalyse report 我的导出.zip`。不用先解压，WeAnalyse 会自己读 zip。

### 2.4 导出后马上做三件事

~~~powershell
weanalyse doctor
weanalyse inspect "D:\wa-export\我的导出.zip"
weanalyse report  "D:\wa-export\我的导出.zip" --from 2025-01-01 --to 2025-12-31 --out "D:\wa-export\2025年度报告.html" --open
~~~

- `inspect` 应显示 `格式：wda-json`、消息数 > 0、日期范围覆盖你想要的时段、会话数与类型分布合理。
- 如果 `warnings` 里有“未知 renderType / 跳过坏行”等：通常不影响整体；先看 `inspect` 的条数是不少。若数量明显不对 → 见 `9` 排查。
- 想做匿名版：加 `--anonymize`，或先 `weanalyse export … --anonymize --out <目录>` 再 report 那个目录。

### 2.5 注意与局限

- WDA 是第三方工具，**不保证对未来微信版本持续兼容**（其 README 免责声明）；微信更新后若 WDA 暂时不能读，等 WDA 更新，或先用“迁移到电脑”的老办法/已有导出。
- 不要开 WDA 的“隐私模式”来做内容分析：它会隐藏身份与正文（只剩占位符），词频和关系榜就没有意义了；隐私模式更适合“只想导出就要分享”的场景。**要匿名请用 WeAnalyse 的 `--anonymize`。**
- 若你的 WDA 版本把“导出聊天记录”放在别的入口：在聊天页找“导出”字样的按钮或菜单即可；核心步骤不变。
- 报告里的“谁最常聊天”等用的是 WDA 提供的显示名（备注/昵称）；数据里没有的联系人可能显示 `wxid_…`。
- 微信 4.x 的“服务号消息”和普通会话在 WDA 里可能是分开的；WeAnalyse 对公众号会话按 `gh_` / `@chatroom` 规则归类（不会硬编码“特殊账号”）。

---

## 3. 路线 C：WeChatMsg / MemoTrace 的 CSV（`wechatmsg-csv`）

### 3.1 什么时候用

- 你**已经**有 WeChatMsg / MemoTrace 导出的 CSV（例如 2023–2024 年留存的），或你还在用微信 3.x 的旧流程。
- **不要**拿微信 4.x 去套旧 MemoTrace 教程。原 WeChatMsg 仓库（42,380 stars）的 README 已写明“此项目很久没有（也不会）更新了”；WeChat-Annual-Report-Generation 的 README 亦写明“必须使用 3.x 版本微信，4.x 版本无法导出数据库”。4.x 用户请走第 1.5 节（本机直读）或第 2 节（WDA JSON）。
- 如果你手上只有一个 CSV、不知道是哪里来的：先用 `weanalyse inspect <文件>` 看它的格式识别结果。

### 3.2 两种列名（WeAnalyse 都认；大小写不敏感，自动去 BOM/空白）

**旧版英文列**（WeChatMsg 0.2.x 等）：

~~~text
localId, TalkerId, Type, SubType, IsSender, CreateTime, Status, StrContent, StrTime, Remark, NickName, Sender
~~~

可能的别名：`StrTalker`、`Date`、`Timestamp`、`is_sender`。其中 `IsSender`（1/0 或 true/false）是**判断收发方向最可靠的列**。

**新版中文列**：

~~~text
消息ID, 类型, 发送人, 时间, 内容, 备注, 昵称, 更多信息
~~~

> 关键差别：**新版中文列没有 `IsSender`**。WeAnalyse 会自动推断（见 `3.3`），但推断可能失效；能拿到旧英文列或 WDA JSON 时优先用它们。

### 3.3 收发方向（is_self）是怎么判断的 —— 为什么可能不准

WeAnalyse 的 `wechatmsg-csv` 适配器按 CONTRACT `2.3` 的顺序判断：

1. `发送人`/`Sender` 等于 `"我"` → `is_self = True`；
2. 有 `IsSender` 列 → 直接按它（1/true → True）；
3. 都没有 → 启发式：
   - `发送人` 与**同一文件会话名**相同 → 视为对方；
   - 在多个单聊文件里都出现、且不等于任何文件名/备注的发送人 → 取出现频次最高者，推断为“我”；
   - 仍无法判断 → `is_self = None`，并给出 warning。
4. 如果最后仍有无法判断的消息，`weanalyse inspect` 的 `warnings` 会出现：
   `无法判断收发方向：请在导出中保留 IsSender 列或使用 WDA JSON`

**实证影响**：如果方向全是 `None`，总消息、时间、类型、词频等仍可算；但“发出/收到比例”“深夜发出”等依赖方向的数字会是 0 或 unknown_direction，报告会显著空。**看到这条 warning，请换 WDA JSON 或带 IsSender 的旧列 CSV。**

### 3.4 怎么导出 CSV

- 经典路径（微信 3.x）：登录电脑微信 → MemoTrace 打开并解析 → 数据 → 导出聊天记录（全部/选择会话）→ 选 **CSV** → 导出到一个文件夹（常见是一会话一个 `.csv`，文件名即会话名）。
- 把导出的**整个文件夹**（或它的 zip）交给 WeAnalyse：
  ~~~powershell
  weanalyse inspect "D:\exports\wechatmsg-csv"
  weanalyse report  "D:\exports\wechatmsg-csv" --from 2025-01-01 --to 2025-12-31 --out 年度报告.html
  ~~~
- 单个 CSV 也可以直接传：既支持“一文件一会话”，也支持 MemoTrace 的单个 `messages.csv` 汇总文件；后者会按每一行的 `TalkerId` 拆分会话，空 ID 单独保留。
- 大型 CSV 使用 `--from/--to` 时会在读取阶段流式过滤目标本地日窗口，不会先把整份文件读成一个大字符串。

### 3.5 其他口径与注意

- **时间**：`StrTime`/`时间` 形如 `YYYY-MM-DD HH:MM:SS`（也支持 `YYYY/MM/DD HH:MM:SS` 与纯 epoch）。不带时区的文本时间按 `--timezone` 解析（默认 `Asia/Shanghai`），不依赖运行机器的时区；ISO 文本自带偏移时保留该偏移。
- **类型**：数字（1 文字、3 图片、34 语音、42 名片、43 视频、47 表情、48 位置、49 链接、50 通话、10000/10002/1000 系统）或中文标签（文本、图片、表情包、语音、视频、文件、位置分享、分享链接、引用消息、转账、红包、系统消息、音视频通话、小程序、名片…）都能映射；未知 → `other` 并 warning。
- **会话名**：默认取文件名（去扩展名）或 `TalkerId` 的映射；`TalkerId` 含 `@chatroom` → 群聊，否则好友；无法确定 → unknown。
- **不要手动改 CSV 的列名顺序/删除列**：适配器按列名（不是位置）读取，但必须有时间与内容列。
- Windows 上 Excel 直接打开 CSV 容易改编码/把数字转科学计数法：**导出后不要拿 Excel 另存**；只要查看，用文本编辑器。



---

## 4. 路线 D：旧 iOS 备份（`legacy-ios`）

### 4.1 它是什么、何时用

这是 WeAnalyse 1.0 时代的格式：旧版 iOS 微信的 `MM.sqlite`（消息）+ `WCDB_Contact.sqlite`（联系人）。**只适用于你手里已经有这种旧文件的情况**。

- 如果你曾经跑过 1.0：看当时新建的 `data\` 目录，里面通常有 `MM.sqlite` 与 `WCDB_Contact.sqlite`；把这两个文件复制出来即可。
- 如果你有 2019 年前后的 iTunes/iTools 备份：可能还能导出这两个文件；现代 iOS 微信请不要指望这条路径（见 `6 与 research `2.2）。
- **不需要、也不能**用 WeAnalyse 打开加密的数据库：如果 `MM.sqlite` 不是明文 SQLite（文件头不是 `SQLite format 3`），WeAnalyse 会报错并告诉你去用“先用成熟工具导出”的路线。

### 4.2 需要的文件

~~~text
你的旧数据文件夹/
├── MM.sqlite               # 必需：消息；每张会话表名为 Chat_<32位十六进制>
└── WCDB_Contact.sqlite      # 可选：联系人；没有它也能工作（名字退化为 wxid，类型多为 unknown）
~~~

- **可以只传 `MM.sqlite` 路径**（同目录若存在 `WCDB_Contact.sqlite` 会自动使用）；也可传整个文件夹。
- `MM.sqlite` 里每张会话表至少包含 `Type`、`CreateTime`、`Message`、`Des` 四列。表名只接受 `Chat_<32位hex>`；其他表忽略。
- 联系人表 `Friend` 的 `dbContactRemark` 是旧版 protobuf 风格的 blob，WeAnalyse 会解析名字；解析不了就回退到 `userName`。**不依赖任何硬编码的 special/custom 名单**。

### 4.3 旧格式的局限（请先知道）

- 消息类型数字随微信版本变化：数字类型按旧版映射（1→文字、3→图片、34→语音、42→名片、43→视频、47→表情、48→位置、49→链接、50→通话、10000/10002/1000→系统）；不认识的数字会看内容特征兜底，否则归 `other`，并在 warnings 里提示。
- 群聊发送者：优先读 `<msg>…fromusername="…"`（单/双引号），其次按 `wxid_xxx:\n内容` 的首冒号切分；找不到就显示 `未知`。**不是 100% 准确**——旧数据的发送者信息本来就不完整。
- 单聊收到的消息：`sender` 直接取会话名（联系人备注）；找不到联系人就显示 wxid。
- `Des == 0` → 我；系统消息（106 等旧类型）→ `sender="系统"`、`is_self=None`；其余 → 对方（`is_self=False`）。
- 旧数据没有“撤回”等可恢复的额外语义；系统消息原文会保留。
- **没有联系人库时**：`conversation_kind` 会退化成 `unknown`；但会话名/群分类可凭 `@chatroom` / `gh_` 规则识别。

### 4.4 验证与出报告

~~~powershell
weanalyse inspect "D:\old-ios-export" --format legacy-ios
weanalyse report  "D:\old-ios-export" --from 2019-01-01 --to 2019-12-31 --out "旧时光2019.html" --open
~~~

`--format` 可省（`auto` 会识别）。若报“没有找到任何 `Chat_` 表”或“不是有效的 SQLite”，多半是：①文件被加密；②`MM.sqlite` 不是真正旧库；③路径指错。

---

## 5. 路线 E：WeAnalyse 交换格式 WIF（`weanalyse`）

**WIF = WeAnalyse Interchange Format**：把任何已支持的数据源规范化成一组可审计、可再导入、可匿名化的 CSV/JSON。

### 5.1 生成

~~~powershell
weanalyse export "D:\wa-export\我的导出.zip" --out "D:\exports\wif-2025"
weanalyse export "D:\wa-export\我的导出.zip" --out "D:\exports\wif-2025-anon" --anonymize
~~~

输出目录包含：

| 文件 | 列 / 字段 |
|---|---|
| `manifest.json` | `format: "weanalyse-interchange"`、`version: 1`、`exported_at`、`generator`、`count`、`source` |
| `conversations.csv` | `conversation_id, conversation_name, conversation_kind` |
| `messages.csv` | `timestamp, conversation_id, is_self, sender, kind, text`（`is_self`：1/0/空；UTF-8-SIG，CSV 正确转义换行） |

### 5.2 什么时候值得用

- **匿名后再分析**：`export --anonymize` 之后，再 `report` 这个目录，成品的联系人/群名/发言人已替换为“好友 01 / 群聊 01 / 成员 01…”这类稳定假名。
- **固定一份可复用的数据快照**：原始导出（JSON/CSV）会被 WDA 或微信更新覆盖；WIF 是你的“年度档案”。
- **换参数重出报告**：同一份 WIF 可用不同 `--from/--to`、`--top`、`--title` 反复渲染，无需再次解析原始导出。
- **给开发者/研究者**：一份稳定、可读、可 diff 的中间格式（schema_version = 1）。

### 5.3 手工制作 WIF（开发者）

单文件内联 CSV 也被接受：只要表头是

~~~text
timestamp,conversation_id,conversation_name,conversation_kind,is_self,sender,kind,text
~~~

- `timestamp`：Unix epoch **秒**（UTC 绝对值）。
- `conversation_kind`：`friend` / `group` / `official` / `unknown`。
- `kind`：`text` / `image` / `voice` / `video` / `sticker` / `link` / `location` / `card` / `call` / `file` / `transfer` / `redpacket` / `quote` / `applet` / `system` / `other`。
- `is_self`：1 = 我，0 = 对方，空 = 未知（系统消息留空）。
- `sender`：自己写 `我`，系统写 `系统`。
- 时间范围过滤会在读取后按 `--timezone`（默认 Asia/Shanghai）的自然日做；`timestamp` 永远按 UTC 秒存。

> 不要为了让“数据看起来完整”而编造 `is_self` 或 `kind`：留空/写 `other` 更诚实，分析时会按 unknown/other 正确统计。

---

## 6. macOS 与 Android 简况

### macOS

- 微信 4.x for macOS 的数据也在 `~/Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/xwechat_files/<账号>/db_storage/message/message_0.db` 一类路径下，**WeChatDataAnalysis 有 macOS 版**（其 README 与 `docs/macos-wcdb-key-capture.md` 说明 macOS 的本地读取流程；2026-12-23 时在 Apple Silicon + 微信 4.1.12 验证，4.1.13 有社区反馈）。
- 做法与 `2` 相同：在 macOS 上跑 WDA → 导出 JSON → 把 zip/目录交给 `weanalyse`（格式 `wda-json`）。WeAnalyse 本身跨平台（Python + 离线 HTML）。
- 旧的 Mac 微信 `msg_0.db` 不是本项目的输入格式；不要直接尝试。

### Android

- Android 微信 8.0.x 的聊天库是 WCDB（SQLCipher 定制版）加密的 `EnMicroMsg.db`；社区方案通常需要 **Root + LSPosed**（例如 `wxkey`，仅 Android 10+ / 微信 8.0.x，<https://github.com/kktwo2923-creator/wxkey>，访问 2026-12-23）。门槛高、有账号风险，**不是普通用户路线，WeAnalyse 也不支持直接读 Android 数据库**。
- **推荐**：在 Android 微信里用“我 → 设置 → 通用 → 聊天记录迁移与备份 → 迁移/备份”，把聊天记录**迁移到 Windows 电脑上的微信 4.x**，然后走第 1.5 节（本机直读）或第 2 节（WDA → JSON）。
- 2025-07 起手机微信还支持把聊天记录备份到 U 盘/移动硬盘等外部存储（入口同上）；这是微信自己的加密备份容器，**不能直接给 WeAnalyse**，主要用于先保住数据。



---

## 7. 隐私与合规（必读）

- **仅限本人数据**。或取得对方明确同意的数据。不要用任何工具处理别人的聊天记录。
- **WeAnalyse 全程本地**：不联网、不登录、不上传、无遥测；报告打开时也**不会请求任何外部资源**（字体、CDN 都没有）。`wechat4` 只读取你**已登录**的本机微信进程与本地库，WeAnalyse 不代你登录。
- **上传即泄密**：别把原始 `messages.json`、`MM.sqlite`、WIF 或未匿名的报告发到网盘/群聊/AI 对话框。
- **分享前先匿名**：

  ~~~powershell
  weanalyse report "D:\wa-export\我的导出.zip" --anonymize --out "匿名年度报告.html"
  ~~~

  `--anonymize` 会把联系人、群名、公众号、发言人做**稳定**替换（好友 01、群聊 01、成员 01…），报告里不出现原名残片。注意：**消息正文里的名字/手机号不会自动去掉**（比如正文写了“张三”）；千万别把未经检查的原文报告直接公开。对外分享前请自己翻一遍词频/高亮里有没有可识别信息。
- **法律边界**：《中华人民共和国个人信息保护法》第 72 条规定自然人因**个人或家庭事务**处理个人信息的，不适用该法；但第 10 条仍禁止非法收集、使用、加工、传输他人个人信息，第 6 条要求最小必要。聊天记录中常有他人的个人信息（姓名、手机号、住址），即使你参与过对话，也**没有权利任意公开**。原文：<http://npc.gov.cn/npc/c2/c30834/202108/t20210820_313088.html>（访问 2026-12-23）。本指南不构成法律意见。
- **第三方工具的合规风险**：WeChatDataAnalysis 的 README 明确“仅可用于处理使用者本人合法持有、管理或已经取得明确授权访问的数据”，并提示“不保证对未来微信版本持续兼容”。历史上 PyWxDump 因收到微信官方律师函而删除全部代码与提交历史（<https://github.com/xaoyaoo/PyWxDump>，2025-10-20，访问 2026-12-23）。`wechat4` 的可选依赖 `wechatauto-replica` 同样用于本人已登录的账号（其 README 也写明仅限本人），并会从微信进程内存取密钥——请自行评估是否使用、并遵守微信平台规则。
- **用完清理**：临时导出的 `messages.json`、`MM.sqlite` 如果不再需要，记得删除；WDA 的密钥/缓存、`wechatauto` 的 workdir/keys 缓存请按其说明保管或删除，不要发给别人。
- **WeAnalyse 不自研解密、不写微信内存、不 Hook、不登录、不写回**。默认 4 类文件适配器只读你指定的文件；`wechat4` 直读由可选第三方 `wechatauto-replica` 完成（用 `ReadProcessMemory` 从**你自己已登录**的微信进程取密钥并解密 workdir），仅限 Windows + 本人账号；不下载媒体、不上传。

---

## 8. 数据源验证：`weanalyse inspect`

拿到数据源（导出文件，或 `wechat4` 直读路径）后先做“三步验收”，比直接出报告更省时间。

### 8.1 看什么

~~~powershell
# 本机直读（wechat4）：加 --from/--to 在读取阶段过滤，最快
weanalyse inspect "D:\WeChatData\xwechat_files" --from 2026-01-01 --to 2026-12-31
# 导出文件（wda-json / wechatmsg-csv / legacy-ios / weanalyse）
weanalyse inspect "D:\wa-export\我的导出.zip"
weanalyse inspect "D:\wa-export\我的导出.zip" --json    # 机器可读：format, path, label, note, messages, conversations, conversation_kinds, start, end, days, types, warnings
~~~

> `inspect` 也接受 `--from` / `--to` / `--timezone`：它们会传给加载层（`wechat4` 在 SQL 里过滤；其他文件适配器在加载后由 CLI 过滤）。看 `format` 是否等于你走的那条路。

`inspect` 会打印（大意）：

- **格式**：`wechat4` / `wda-json` / `wechatmsg-csv` / `legacy-ios` / `weanalyse`；
- **消息数**、**会话数**与 `conversation_kinds`（好友/群聊/公众号/未知）；
- **日期范围** `start` ~ `end`、`days`；
- **消息类型分布** `types`；
- **warnings**（如“跳过 N 条无法解析的消息”“无法判断收发方向…”）。

### 8.2 验收标准（对照你的直觉）

| 检查 | 期望 | 不对时看 |
|---|---|---|
| 格式 | 与你走的路线一致（直读 → `wechat4`；WDA → `wda-json`；CSV → `wechatmsg-csv`；旧库 → `legacy-ios`） | 用 `--format` 显式指定；看 `9` |
| 消息数 | 和你印象中的量级一致；不是 0 或只有几十 | 是否导了“当前会话”；ZIP 是否放错；导出时是否选了时间过滤 |
| 日期范围 | `start`/`end` 覆盖 2025 全年（或你导出的区间） | 时区；导出时是否选择了范围；见 `9`“日期差一天” |
| 会话 / 类型 | 有好友、群聊等多个会话；类型里有文字+图片等 | 类型是不是只导了文本；是否没带联系人库（仅 legacy） |
| warnings | 能解释；没有“收发方向无法判断” | 换 WDA JSON 或带 `IsSender` 的旧 CSV |
| `doctor` | 各项 OK（Python、jieba、模板、ECharts、可写目录） | 按提示修复；`python -m weanalyse doctor` |

### 8.3 出报告与自检

~~~powershell
weanalyse report "D:\wa-export\我的导出.zip" --from 2025-01-01 --to 2025-12-31 ^
  --out "D:\wa-export\2025年度报告.html" --save-json "D:\wa-export\payload.json" --open
~~~

- 默认输出 `outputs/report.html`；终端会打印报告路径与摘要（`--quiet` 可静音）。
- 加 `--anonymize`：匿名后分析；加 `--top N` 调 Top 列表长度；`--max-words N` 调词频榜长度；`--title` 改标题；`--timezone` 改分桶时区（默认 `Asia/Shanghai`）。
- `--save-json` 会存下报告用的 payload（含 `meta`、`summary`、`highlights`、`time`、`relations`、`content`、`conversations`、`methodology`、`warnings`），供复核/二次开发。
- `weanalyse doctor` 会检查 Python 版本、jieba、时区数据、核心模块、报告模板、ECharts 资源与 `outputs/` 可写性。



---

## 9. 常见错误排查

| 现象 / 报错（中文提示大意） | 可能原因 | 怎么办 |
|---|---|---|
| `无法识别这个数据源（unknown）` | 不是 5 种可识别格式之一；ZIP 里没有 `messages.json`；或目录选错 | 先 `weanalyse inspect`；必要时 `--format wechat4`（或 wda-json 等）；直读请给含 `db_storage` 的目录；不要把 WDA 的 HTML 当 JSON |
| `这不是有效的 SQLite 数据库` / 文件头不是 SQLite | `MM.sqlite` 被加密（现代 iOS）；或文件不是旧库 | 文件适配器不解密；改用第 1.5 节直读（Windows 微信 4.x）或 WDA 路线（第 2 节）；旧数据请确认文件头是 `SQLite format 3` |
| `没有找到任何 Chat_ 表` | `MM.sqlite` 不是旧版聊天库；或路径只传了 `WCDB_Contact.sqlite` | 确认 `--format legacy-ios` 且文件真的是旧版 `MM.sqlite`；把两个文件放同一目录 |
| `没有可分析的消息` / 报告为空 | 导出时只选了“当前会话”且该会话无消息；时间过滤把数据全排除了；CSV 时间列解析失败 | 先 `inspect` 看 messages 与 start/end；检查 `--from/--to`；看 `warnings` |
| `warnings`：`无法判断收发方向…` | 新版中文 CSV 没有 `IsSender` 列，且发送人推断失败 | **优先换 WDA JSON**；或换带 `IsSender` 的旧英文 CSV；否则“发出/接收”类指标不可用 |
| 日期差一天 / 凌晨消息跑到前一天 | 导出文本时间的实际时区与所选分析时区不一致 | 比较 `inspect` 的 `start/end`；显式设置 `--timezone`，例如 `--timezone Asia/Shanghai` |
| 提示缺少 `wechat4` / 需要 `wechatauto` | 没装可选依赖，或 Python 是 32 位 | 仓库根运行 `pip install -e ".[wechat4]"`；`python -c "import wechatauto"` 验证；必须用 64 位 Python |
| 直读报「数据库无可用密钥」/ 读不到 | 微信未登录；权限与微信不一致；32 位 Python；多账号选错 | 登录微信 4.x 并保持运行；用与微信相同的 Windows 用户；给账号目录 `...\<wxid>_<后缀>`；可试 `python -m wechatauto.diagnose_keys`；仍不行回退 WDA JSON |
| 传了 `Backup\<wxid>` 仍读不到 | Backup 只有 RMFH 元数据、不是数据库；找不到同账号 db_storage | 用同账号的 `xwechat_files\<wxid>_<后缀>\db_storage` 或 `xwechat_files` 根；Backup 只当线索 |
| 直读很慢 / 占用大 | 没传 `--from/--to`，扫了 2015 年以来的 210 万条；首次解密 workdir 较慢 | 加 `--from 2026-01-01 --to 2026-12-31`；先 `inspect` 再 `report`；首次建 workdir 耐心等 |
| 直读条数和预期不一样 | 时间范围/时区；多个微信账号选错 | `inspect` 看 `start/end`；多账号一定给账号目录；试 `--timezone` 看边界 |
| 微信升级后直读报解析/密钥错误 | `wechatauto-replica` 尚未适配新版本 | 更新 `wechatauto-replica` 或等适配；回退第 2 节 WDA JSON；不要硬改微信数据 |
| `--from` 报错 / 日期不合法 | 格式不是 `YYYY-MM-DD`，或开始晚于结束 | 用 `2025-01-01` 这种格式；开始 ≤ 结束 |
| `PermissionError` / 无法写入 | 目标文件被 Excel/浏览器占用；无写权限 | 关闭占用文件；`--out` 换到可写目录；`doctor` 看 `outputs/` 可写性 |
| `weanalyse 不是可识别的命令` | 没安装到 PATH / venv 未激活 | `python -m weanalyse …` 等效；确认 `pip install -e .` 已执行；`weanalyse doctor` |
| 报告打开没图 / 一直空白 | 浏览器禁用 JS；或下载的 HTML 不完整 | 用 Chrome/Edge/Firefox 直接打开本地 `.html`；确认文件完整；**不需要联网**（若看到联网请求，说明拿错了文件） |
| 报告数字看起来比实际少很多 | 导出时选了消息类型子集 / 时间范围 / 单个会话；WDA 的“隐私模式”把正文变占位符 | 重新用“全部会话 + 全部时间 + 全部类型 + 非隐私模式”导出 JSON；`inspect` 复核 |
| WDA 里看不到“导出聊天记录” | WDA 版本界面变化；或还没有打开会话 | 打开任意会话，在聊天页顶栏找“导出”图标/文字；升级 WDA；看它的 README/官网 |
| WDA 提示读不到数据库 / 需要重启微信 | 微信版本更新、密钥/权限问题 | 按 WDA 的界面提示操作；仍不行就等 WDA 更新；**不要**自己乱删微信数据 |
| 微信 4.x 想用 MemoTrace | 旧 MemoTrace 只支持 3.x | 换第 1.5 节直读或第 2 节 WDA JSON；不要拿 4.x 去试旧教程 |

**先别慌**：报错时按“`weanalyse inspect` → `weanalyse doctor` → 看 `--debug`”的顺序排查。`--debug` 会显示完整调用栈（只用于你自己排查，发到公开 issue 前请先脱敏）。



---

## 10. 附录

### 10.1 WDA `renderType` → WeAnalyse `kind`（CONTRACT `2.2`）

| renderType | kind | renderType | kind |
|---|---|---|---|
| `text` | `text` | `image` | `image` |
| `voice` | `voice` | `video` | `video` |
| `emoji` | `sticker` | `link` | `link` |
| `location` | `location` | `card` | `card` |
| `call` / `voip` | `call` | `file` | `file` |
| `transfer` | `transfer` | `redpacket` / `redPacket` | `redpacket` |
| `quote` | `quote` | `applet` / `miniProgram` | `applet` |
| `chatHistory` | `other` | `system` | `system` |

其他无法识别的 → `other`（按中文标题兜底）；system → `sender="系统"`、`is_self=None`。

### 10.2 旧 iOS 数字 → `kind`（CONTRACT `2.1`）

| 数字 | kind | 数字 | kind |
|---|---|---|---|
| 1 | text | 3 | image |
| 34 | voice | 42 | card |
| 43 | video | 62 | video |
| 47 | sticker | 48 | location |
| 49 | link | 50 | call |
| 10000 / 10002 / 1000 | system | 其他 | 看内容特征 → 否则 `other` |

### 10.3 常用命令速查

~~~powershell
weanalyse --help
weanalyse --version
weanalyse doctor
weanalyse demo --out demo-data --report demo-report.html
# 2026-12-23 新增首选：本机直读（先 pip install -e ".[wechat4]"）
weanalyse inspect "D:\WeChatData\xwechat_files" --from 2026-01-01 --to 2026-12-31
weanalyse report  "D:\WeChatData\xwechat_files" --from 2026-01-01 --to 2026-12-31 --out outputs\wechat4-2026-report.html --anonymize
weanalyse inspect <SOURCE> [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--timezone TZ] [--format auto|legacy-ios|wda-json|wechatmsg-csv|weanalyse|wechat4] [--json]
weanalyse report  <SOURCE> [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--out FILE] [--title TEXT]
                  [--top N] [--max-words N] [--timezone Asia/Shanghai] [--anonymize]
                  [--save-json FILE] [--open] [--quiet]
weanalyse export  <SOURCE> --out DIR [--anonymize] [--format ...]
~~~

### 10.4 资料出处（访问日期均为 2026-12-23）

- WeChatDataAnalysis：<https://github.com/LifeArchiveProject/WeChatDataAnalysis>（README、`wrapped/cards`、`docs/macos-wcdb-key-capture.md`）
- WeChatMsg：<https://github.com/LC044/WeChatMsg>；AnnualReport：<https://github.com/LC044/AnnualReport>
- WeChat-Annual-Report-Generation：<https://github.com/Jintian-JTST/WeChat-Annual-Report-Generation>
- wechat-analyzer：<https://github.com/xiaciyiding24/wechat-analyzer>
- PyWxDump 移除通知：<https://github.com/xaoyaoo/PyWxDump>
- wx-dump-4j：<https://github.com/xuchengsheng/wx-dump-4j>
- 微信 4.x 目录结构旁证：<https://pypi.org/project/wechatauto-replica/1.2.6/>、<https://github.com/ZedeX/weixin-decrypte-script/blob/main/WEIXIN_DECRYPT_GUIDE.md>
- **`wechat4` 可选直读依赖**：wechatauto-replica <https://pypi.org/project/wechatauto-replica/1.3.0.13/>（Apache-2.0 per pip metadata）；项目页 <https://github.com/fanyuantaier/wechatauto-replica>；已在 Windows 微信 4.x + wechatauto-replica 1.3.0.13 组合上完成本机只读验证（个人统计已脱敏）
- macOS 路径：<https://github.com/LifeArchiveProject/WeChatDataAnalysis/blob/main/docs/macos-wcdb-key-capture.md>
- iOS 备份与加密：<https://support.apple.com/en-us/108366>、<https://support.apple.com/en-us/108809>、<https://support.apple.com/guide/security/keybags-for-data-protection-sec6483d5760/web>
- 2025 微信聊天记录备份更新：<https://m.gmw.cn/2025-07/05/content_1304075569.htm>
- Android wxkey：<https://github.com/kktwo2923-creator/wxkey>
- 个人信息保护法：<http://npc.gov.cn/npc/c2/c30834/202108/t20210820_313088.html>
- 更完整的研究与论据：见 [research.md](./research.md)。

### 10.5 wechat4 的 local_type → kind（CONTRACT `2.6`）

- `1`→text、`3`→image、`34`→voice、`43` / `219043332145`→video、`47` / `11000`→sticker、`48`→location、`50`→call、`10000`→system、`42` / `66`→card、`49` / `21474836529` / `292057776177` / `12884901937` / `4294967345` / `326417514545` / `17179869233`→link、`244813135921`→quote、`141733920817` / `154618822705`→applet、`25769803825`→file、`8589934592049`→transfer、`8594229559345`→redpacket；其余（含 `34359738417`、`227633266737`、`81604378673`、`266287972401` 等）→ `other`（可再按 content 的 `<appmsg>` / `<img` 特征兜底）。
- `warnings` 会给出 type_code 分布，帮助确认未知类型；会话 kind：`@chatroom`→group、`gh_`→official、其余 friend；`conversation_id` = username。
- 发送者：`real_sender_id` 必须按**消息所在分片**的 `Name2Id` 解析；`sender_username == db.wxid` → is_self；群聊文本前缀 `<sender>:\n正文` 要去掉；自己 = `我`、系统 = `系统`。

> 文档中的部分 WDA 界面文案参考 WeChatDataAnalysis 2026-12 的 Vue 源码（`ChatExportDialog.vue` 等）；不同版本可能措辞不同，以你屏幕上的为准。
