# WeAnalyse 2.0 · 信息收集与设计依据（research）

> 研究日期：**2026-12-23**（以下所有外部链接的访问日期均为这一天，除非另有说明）
> 作者：researcher（task-1） · 状态：已完成 v1
> 配套文档：[data-sources.md](./data-sources.md)（面向普通用户的数据获取指南）、[GOALS.md](./GOALS.md)、[CONTRACT.md](./CONTRACT.md)

**阅读约定**：全文用三种标签区分证据强度，避免把推断当事实。

- **【事实】** 有直接证据：旧代码行号、git 提交、GitHub API 返回值、项目 README/源码原文、官方文档原文。
- **【推断】** 由事实推出的判断，可能存在未验证前提；文中写明依据。
- **【建议】** 对 WeAnalyse 2.0 的设计决策，对应任务/契约条目。

> 路径说明：旧代码以现行路径 `SimpleMode/…`、`ExpertMode/…` 记录。按 GOALS 计划归档后，前缀为 `archive/legacy-2019/`。
> 外部数字（stars / forks / 时间）是 2026-12-23 用 GitHub REST API 匿名读到的快照，会随时间变化；引用时请保留日期。
>
> **2026-12-23 补遗（task-10）**：用户新增「直接解析当前电脑微信数据」要求后，新增可选格式 **`wechat4`**（本机 Windows 微信 4.x 直读）；实测与边界见 **§2.6**，推荐顺序变为：**先直读 → 再导出**。原有 4 类文件格式与结论不变。

---

## 0. 一页结论（TL;DR）

| # | 结论 | 证据强度 |
|---|---|---|
| 1 | 旧版是 **15 个 Python 文件、2,730 行、68 个函数、0 个测试** 的单机脚本集合；SimpleMode 与 ExpertMode 是同一套逻辑的两份拷贝（21 个同名函数，三个姊妹文件文本相似度 62.5%–80.7%）。 | 事实（`1.5`） |
| 2 | 旧版的核心问题不是“少了某个图”，而是**把 2019 年、具体微信号、具体群表名、固定路径写死在代码里**：`start_time = "2019-01-01"`、15 个 special + 2 个 custom 群表、21 个 chat id 字面量、43 行 SQL 用字符串拼接。 | 事实（`1.6`） |
| 3 | 旧版的展示是**约 29 个分散的 pyecharts 0.5.11 HTML/TXT/PDF**；pyecharts 0.5.11 发布于 2018-09-09（当前 2.1.0 发布于 2026-02-10），代码使用 `is_*` 旧式参数 62 处；没有统一入口、移动端、打印、可访问性与叙事。 | 事实（`1.6`、`4.1`） |
| 4 | **2025–2026 的主流入口是“先由成熟工具在自己的电脑上导出，再交给分析器”**：Windows 微信 4.x 数据在 `xwechat_files/<账号>/db_storage`（`message/message_0.db` 分片等，SQLCipher 加密的 SQLite）；WeChatDataAnalysis 是当前最活跃的 4.x 导出/分析工具（4,749 stars；2026-12-23 仍有提交；v2.10.2 于 2026-12-16 升版）。 | 事实（`2.3`） |
| 5 | **iOS 已不是“明文 MM.sqlite 直接可读”的可靠路径**：旧指南用的 `/var/mobile/Applications/…` 沙盒路径属 iOS 8 以前；现代沙盒 UUID 随机、数据库布局/加密状态随版本变化，公开资料对是否加密仍互相矛盾。legacy-ios 适配器只服务**已经拿到的旧数据库**，不能当作现代 iOS 的获取方案。 | 事实 + 推断（`2.2`） |
| 6 | 竞品证明“**年度总结/Wrapped 式叙事**”能打动人（WeChatDataAnalysis 的 wrapped 卡片、AnnualReport 的 2024 模板、WeChat-Annual-Report-Generation 的单文件滚动报告），但多数要么**手填数据**、要么**依赖 Node/重依赖/在线页面**，缺少一个“任意导出 → 一份离线自包含报告”的轻量、可复核方案。 | 事实 + 推断（`3`） |
| 7 | 隐私与合规上，**只处理本人合法持有的数据、全程本地、无遥测、支持匿名化**是底线；PIPL 第 72 条对“个人或家庭事务”有例外，但不等于可以处理他人数据。GitHub 上 PyWxDump 因律师函删库（2025-10-20），是“不要在 WeAnalyse 内做解密/密钥提取”的现实理由。 | 事实（`2.5`） |
| 8 | 技术选型结论：**不用 pyecharts**；内嵌 ECharts 6.0.x 的 Apache-2.0 构建（6.0.0 发布于 2025-07-30，6.1.0 为 2026-05-19 最新）做交互图，日历热力/词云用轻量 DOM/SVG；报告 = 单 HTML、无外部请求、含方法论与隐私声明、键盘可用、可打印。 | 建议（`4`、`5`） |

**对设计最直接的三条映射**（详见 `5`）：

1. **把“取数”与“分析”切开**：WeAnalyse 读取 5 种格式 —— 4 种**已导出**文件（`legacy-ios` / `wda-json` / `wechatmsg-csv` / `weanalyse`）加 1 种可选的本机直读（`wechat4`，由第三方 `wechatauto-replica` 完成密钥读取与解密；见 §2.6）。WeAnalyse 自身不自研解密算法、不写微信内存、不 Hook。
2. **数据源优先级（2026-12-23 修订）**：**本机 Windows 微信 4.x 直读 → `wechat4`** 是当前首选（可选依赖）；其次是 **Windows 微信 4.x + WeChatDataAnalysis 的 JSON → `wda-json`**；**WeChatMsg/MemoTrace CSV → `wechatmsg-csv`** 做兼容；旧 iOS 数据库 → `legacy-ios`；`weanalyse` WIF 是本项目自己的稳定交换格式。
3. **报告是一次性阅读路径**：Hero → 总览 → 时间 → 关系 → 内容 → 方法/隐私，高光卡片从真实数字生成，不给人格/心理结论；所有指标有口径。

---

## 1. 旧项目 WeAnalyse 1.0 审计

### 1.1 项目档案（事实）

GitHub REST API 返回（2026-12-23 查询，仓库主页 <https://github.com/ContrapunctusXIV/WeAnalyse>）：

| 字段 | 值 |
|---|---|
| full_name | `ContrapunctusXIV/WeAnalyse` |
| description | `iOS微信数据库分析工具` |
| created_at | 2019-01-24T05:49:34Z |
| pushed_at | 2020-03-01T14:38:48Z |
| stargazers / forks | 23 / 4 |
| license | GPL-3.0 |
| default_branch | master |
| archived | false |

本地 git 证据（`git log`，2026-12-23）：

- **36 个提交**，首个提交 `dc358d8 2019-01-24 Initial commit`，最后一个 `09540a8 2020-03-01 添加时间筛选`；2019 年 35 个、2020 年 1 个。
- 提交者：ContrapunctusXIV 多个邮箱身份 30 次，其余 5 次来自 Shawn Xu、hezh、unknown。主要作者一人。
- HEAD 时跟踪文件 **19 个**（LICENSE、README.md、run.bat、.gitattributes + 15 个 py）。没有 `tests/`、`.github/`、`requirements*.txt`、`pyproject.toml`、`setup.py`、lock 文件、CI 配置。
- 没有任何 release/tag/依赖锁定文件（本地 `git tag` 为空）。

> 注：按 `git ls-files` 与文件系统清点，旧代码为 **15 个 Python 文件**（SimpleMode 7 + ExpertMode 8）。本文以 15 为准。

### 1.2 旧项目功能清单（从代码逐函数核对）

`SimpleMode/autoRun.py` 的 `AutoRun()` 是唯一的端到端入口，顺序串行调用下列函数；若按 Top 10 群聊计算，**一次运行产出 22 个 HTML、6 个 TXT、1 个 PDF，共 29 个文件**。

| 功能 | 旧实现（文件:函数） | 产物（outputs/ 下） | 备注 / 口径 |
|---|---|---|---|
| 基础数据 | `basicData.BaseData` | `基本数据.txt` | 好友数、群数、总发出/接收（全部/好友/群聊）、平均消息长度、自己撤回/被撤回次数 |
| 表情包排行 | `basicData.MostEmoji` | `表情包数据.txt` | 只按 `md5="…"` 数表情；群聊只数 Des=0、单聊只数 Des=1（不完整） |
| 消息类型分布 | `basicData.TypeAnalyse` | `消息类型（仅好友）（饼图）.html` | 仅单聊；发出/接收双环；10 种数字类型；10002→10000、62→43 归并 |
| 群聊发出消息排名（全量） | `groupAnalyse.GroupRankingAll` | `所有群聊发出消息排名（柱状图）.html` | 按 SentFrom 统计，去掉 "system" |
| Top 10 群聊的群内排行 | `groupAnalyse.GroupRankingSingle` ×10 | `1.…排名前十群聊中的发出消息排名（柱状图）.html` … | num=25，按群表总条数取 Top 10 |
| 单聊消息总量排行 | `basicData.RowAnalyse` | `消息总量（柱状图）.html` | 按表条数降序 |
| 深夜消息（1–6 点） | `basicData.TimeSlice` | `深夜消息（1-6点）.txt` | **与 2.0 的 [0,5] 口径不同**；输出原始聊天文本（含内容） |
| 消息最多的一天 | `basicData.MostDay`（Des=0/1 各一次） | `消息最多的一天（接收）.txt`、`…（发送）.txt` | 只统计单聊；`Chat_b7ebbe…` 被硬编码排除 |
| 未回复统计 | `usageAnalyse.Lonelydude` | `未回复的消息.txt` | 定义是“某天有发出无接收 / 有接收无发出”，不是逐条 reply；含原始文本 |
| 使用日历热力图 | `usageAnalyse.UsageAll` ×3 | `使用日历-发出（全部）…` 等 3 个 HTML | 发出全部 / 发出个人 / 接收个人；pyecharts Calendar HeatMap |
| 时频分布（星期×小时×5 分钟） | `timeAnalyse.TimeAll` ×2 | `时频分布-接收（个人）…`、`…发出（全部）…` | 7×24×12 的 numpy 数组 + 柱状图 |
| 消息总量走势 | `timeAnalyse.RowLine` | `总量走势（折线图）.pdf` | matplotlib 折线，Top 10 单聊；每条取 id%20==1 抽样 |
| 词云（4 份） | `wordcloudAnalyse.WordcloudAll` ×4 | `接收词频（个人）…` 等 4 个 HTML | jieba 分词；`skip_useless` 默认 0 → 除非调用方传 1，否则不过滤停用词；有 200+ 个硬编码停用词 |
| **ExpertMode 特有** | | | |
| 导入 MySQL | `toMySQL.py`（`CreateTable` / `GetGroupData` / `GetOthersData` / `InsertFriends`） | MySQL `wechat` 库 | 先 DROP 再建表；按表逐条 INSERT；再全部查询走 `getChat.py` |
| 撤回率排行 | `ExpertMode/baseAnalyse.BaseAnalyse` | 仅终端 print | 撤回数/总条数（条数 >100 才计）；对“撤回消息”文本计数 |
| 地理词频 | `ExpertMode/geoAnalyse` | Geo 地图（依赖 `../../geodata/data.sqlite`） | 用 jieba 分词后去匹配全国省市区名，**不是真实定位数据** |
| 时间筛选 | 2020-03-01 最后提交（`09540a8`） | — | 只把 `start_time/end_time` 作为参数向下传，`AutoRun` 仍写死 2019 |

**【推断】** 这套功能覆盖了 1.0 时代“总量/时间/关系/内容”的直觉维度，但它把“维度多”误当成“价值大”：29 个文件没有阅读顺序、没有结论、没有一个问题回答“所以呢”。这正是 2.0 以“一页叙事 + 4 大篇章 + 方法”替代“散落图表”的原因（GOALS `3、`7）。

### 1.3 数据流与架构（事实）

`SimpleMode`（直接读 SQLite）：

~~~
iTunes 备份 → iTools 导出 → data/MM.sqlite + data/WCDB_Contact.sqlite
        │
        ├─ basicTool.GetChatrooms()
        │     └─ 读 sqlite_master 找名字含 "Chat_" 的表 (basicTool.py:271-276)
        │           └─ ChatroomType() → GetWXID() → MD5(wxid) → 群/个人/公众号 (108-121)
        ├─ basicTool.GetRowNum / getAvgLen / GetData / GetGroupData / GetOthersData
        │     └─ 每条查询新建 sqlite3 连接 (SqliteInit, 8-17)
        │     └─ 群聊用正则从 Message 抽 fromusername / 冒号前缀 (GetGroupData, 132-202)
        └─ 6 个分析模块 → pyecharts.render / TXT / matplotlib PDF
~~~

`ExpertMode`（同一套逻辑 + MySQL 中继）：

~~~
MM.sqlite → toMySQL.GetAllChatrooms → ChatroomType → CreateTable + 逐条 INSERT → MySQL
                     → getChat.GetChatrooms / GetData → 各分析模块 → ../../output/
~~~

**架构特征**：没有 `Dataset` / 统一消息模型 / 适配层；每个分析函数自己调 SQL、自己猜发送者、自己格式化输出。**分析逻辑与展示逻辑在同一函数里**（算完直接 `pie.render(path=…)` 或 `f.write`），所以无法测试、无法复用、无法换输出格式。这是 CONTRACT `1` 的“`Message/Dataset → analytics payload → report` 三层只经契约耦合”的直接反例。

### 1.4 依赖清单（事实）

`run.bat` 全文 15 行，依次执行（没有 venv，全部装进全局 Python）：

| 依赖 | 锁定 | 说明 |
|---|---|---|
| pip / Cython / wheel / setuptools | `--upgrade` | 每次运行升级工具链 |
| numpy | 无 | 矩阵/热力数组 |
| jieba | 无 | 分词 |
| lxml | 无 | 引入但旧代码几乎没用 |
| matplotlib | 无 | PDF 折线 + 中文字体 `DengXian` |
| pandas | 无 | 读入但几乎没实际使用 |
| **pyecharts==0.5.11** | **唯一锁定** | 0.5.x 旧 API |
| pyecharts-snapshot | 无 | PhantomJS 截图（ExpertMode 里 import 了 `make_a_snapshot` 但未用） |
| PyMySQL | 无 | ExpertMode MySQL |

模块级 import 统计（15 个文件中的文件数）：`pyecharts` 10、`matplotlib` 9、`numpy` 10、`jieba` 4、`pymysql` 3、`sqlite3` 3。

**【事实】** 没有 `requirements.txt` / lock / Python 版本约束；**没有 tests/ 与 CI**（`git ls-files` 中无任何 test/CI 文件；`git log` 无 CI 提交）。

### 1.5 代码规模与重复度（事实，脚本统计）

统计方法：对 15 个文件做 `ast.parse` 计 `FunctionDef`，行数 = `splitlines()`（含注释与空行）；相似度 = `difflib.SequenceMatcher.ratio()`。

| 目录 | 文件数 | 行数 | 函数数 | 类数 |
|---|---:|---:|---:|---:|
| SimpleMode | 7 | 1,265 | 32 | 0 |
| ExpertMode | 8 | 1,465 | 36 | 0 |
| **合计** | **15** | **2,730** | **68** | **0** |

最大的三个文件：`ExpertMode/toMySQL.py` 355 行 / 9 函数；`ExpertMode/baseAnalyse.py` 340 行 / 7 函数；`SimpleMode/basicData.py` 329 行 / 7 函数。

| 重复对照 | SequenceMatcher 相似度 |
|---|---:|
| `SimpleMode/usageAnalyse.py` ↔ `ExpertMode/usageAnalyse.py` | **80.7%** |
| `SimpleMode/timeAnalyse.py` ↔ `ExpertMode/timeAnalyse.py` | **72.5%** |
| `SimpleMode/wordcloudAnalyse.py` ↔ `ExpertMode/wordcloudAnalyse.py` | **62.5%** |
| `SimpleMode/basicData.py` ↔ `ExpertMode/baseAnalyse.py` | 53.1% |
| `SimpleMode/basicTool.py` ↔ `ExpertMode/toMySQL.py` | 33.9% |

两份模式共享 **21 个同名函数**（`GetWXID`、`GetRowNum`、`GetData`、`GetGroupData`、`GetOthersData`、`ChatroomType`、`TimeAll`、`UsageAll`、`WordcloudAll`、`Lonelydude`、`MostDay`、`MostEmoji`、`TypeAnalyse`、`RowAnalyse`、`RowLine`、`Normal`、`SqliteInit` …）。**0 个类、0 个类型标注、0 个测试函数**。

### 1.6 带证据的问题清单

严重度：**S1** 会直接产生错误结果/无法运行；**S2** 影响正确性/性能/可维护性；**S3** 体验/卫生问题。

| # | 级别 | 问题 | 证据（旧代码） | 影响 | 2.0 的对应 |
|---|---|---|---|---|---|
| 1 | S1 | **年份写死 2019** | `SimpleMode/autoRun.py:10-11` `start_time = "2019-01-01"` / `end_time = "2019-12-31"` | 2020 年以后直接运行，查询范围几乎为空（或旧数据） | `--from/--to` + 默认取数据自身日期范围；`dataset_date_range` |
| 2 | S1 | **日期截止按 00:00 截断** | `basicTool.py:69-73`、`225-229`：`time.mktime(strptime(end_time,"%Y-%m-%d"))` 得当日 00:00，SQL `CreateTime<=end_time_stamp` | `end_time="2019-12-31"` 实际只到 12-31 00:00，**漏掉最后一天** | `filter_dataset` 用 `datetime.combine(end, time.max, tz)` 含端点（CONTRACT `1`） |
| 3 | S1 | **special/custom 账号名单写死**（按个人偏好改分类） | `basicTool.py:107-113`：15 个 `special_chatroom` + 2 个 `custom_chatroom`；`ExpertMode/toMySQL.py:62-68` 原样复制；注释“如果有些人是复读机，那我建议你把他们视作公众号” | 换账号/换数据即错；泄露原作者熟人关系；分类不可解释 | `conversation_kind` 只按 `@chatroom` / `gh_` / 联系人表规则推导，**不设任何名单**（CONTRACT `2.1`） |
| 4 | S1 | **chat id / 微信号硬编码在可运行入口** | `basicData.py`、`timeAnalyse.py`、`usageAnalyse.py`、`groupAnalyse.py`、`wordcloudAnalyse.py` 的调试入口曾包含具体会话表 ID 与微信号；`toMySQL.py` 另有 `notuse` 列表 | 新数据上 `__main__` 报错或空跑；把“调试对象”留在源码里 | 任何示例只用 `weanalyse demo` 的合成数据；当前发布树中的旧标识已脱敏 |
| 5 | S1 | **SQL 字符串拼接**（表名与用户名都拼） | 43 行 SQL 含 `+chatroom` / `+i` / `+j`；例：`basicTool.py:146`、`233`；`basicTool.py:50` `"… userName='"+WXID+"'"`；`GetChatrooms` `row[0].find("Chat_")!=-1`（`:275`）把任何含 Chat_ 的表也接受 | 恶意/损坏的数据库可注入或崩；表名无法证明可信 | 只读 URI + `PRAGMA table_info` 适配列；表名仅接受 `^Chat_[0-9a-fA-F]{32}$` 且必须是 `sqlite_master` 里的真实表；参数化 query（CONTRACT `2.1`） |
| 6 | S1 | **每条查询新开连接 + N+1 / 全表扫描** | `SqliteInit` 每次 `sqlite3.connect`（`basicTool.py:8-17`）；`GetChatrooms` 对每表调 `ChatroomType`（`:277-283`）→ `ChatroomType` 调 `GetWXID`（`:115-121`）→ `GetWXID` 全表扫 `Friend`（`:19-38`）；⇒ O(会话数×联系人数)。`BaseData` 每会话 4 次 `GetRowNum`（`basicData.py:41-49`）。`usageAnalyse.Lonelydude` 对“无回复日期 × 全部会话”逐日逐表查询（`:108-140`） | 几万条消息、几十个会话就要几分钟；且每次查询都 `commit()` | 一次加载为 `Dataset`，内存单遍聚合；CONTRACT 性能目标 3 万条 ≤3s |
| 7 | S2 | **读连接也写、无只读、无事务一致性** | `SqliteInit` 中 `sqlite_conn.commit()`（`:15`），`sqlite3.connect(db)` 可写打开 | 误写/锁文件；对借来的备份不安全 | `file:...?mode=ro&immutable=1` 只读 URI；每 DB 只开一次连接；坏行进 warnings |
| 8 | S2 | **空数据/缺类型直接崩** | `MostEmoji` `pattern.findall(row[0])[0]`（`basicData.py:94`）、`sorted_list_to[0]`（`:124`）；`MostDay` `sorted_list[0]`（`:293`）；`UsageAll` `max(day_counter)` / `params[0][0]`（`usageAnalyse.py:54-71`）；`np.mean([])` → NaN（`basicData.py:68-69`）；`ExpertMode/baseAnalyse.py` 的 `TypeAnalyse` 用空 dict 后访问全部 10 个键（`:133-183`） | 某类型不存在/没有表情，整条流水线挂掉或出 NaN | `AnalyticsError` 中文可读；空 highlights 跳过；所有指标有 0 兜底、禁 NaN（CONTRACT `3`） |
| 9 | S2 | **类型统计的接收分支依赖 Des 恒为 1** | `basicData.py:144-147`：`single_type_counter_from[j[0]] += j[1]` | Des 语义一变（旧数据可能有 2/其他值）就悄悄算错 | 统一 `is_self: bool 或 None`；口径写在 `methodology.notes` |
| 10 | S2 | **群聊发送者用脆弱正则解析 XML / 冒号前缀** | `basicTool.py:132-202`：`fromusername.*?"(.*?)"`；`"\n".replace`、`replace(SentFrom+":",'')`；`<msg>` 判断只认 `[:5]`；失败 → `"unknown"` / `"我是"` 猜测 | 昵称含冒号、XML 属性顺序、英文系统消息 → 错归属/丢内容；没有结构化解析 | 正则只做安全提取（不 `eval`）；优先 `fromusername`（单/双引号）再首冒号；未知 sender 填 `"未知"`；保留原文摘要 |
| 11 | S2 | **系统/撤回消息语义混在解析里** | `basicTool.py:157-168`：把 `Des` 就地改成 0；`"撤回消息"` 文本替换；`GetOthersData` 对撤回消息 `Des = 0`（`:243-250`） | 系统消息的 `is_self` 语义错误；撤回消息被当成自己发的 | `kind="system"` + `is_self=None` + `sender="系统"`（CONTRACT `1、`2.1） |
| 12 | S2 | **深夜口径不一致** | 1.0 `TimeSlice(1,6)`（`basicData.py:268-273`，`autoRun.py:47`）是 **01:00–06:00**，含所有类型 | 与 2.0 `[0,5]` 的 00:00–05:59 定义不同；换实现就换答案 | CONTRACT `3` 固定 `late_night = hour ∈ [0,5]`，写进方法论 |
| 13 | S2 | **时间全部走本地 `time.mktime` / `localtime`** | 22 处 `time.mktime(time.strptime(...))`；`time.localtime` 分桶；如 `timeAnalyse.py:50`、`usageAnalyse.py:21` | 换时区/夏令时结果偏；无 `--timezone` | `zoneinfo.ZoneInfo` 显式时区；默认 `Asia/Shanghai`（CONTRACT `3`） |
| 14 | S2 | **性能：逐行 INSERT 不是 executemany** | `toMySQL.py:128-131`、`155-158`：`for line in well_tempered_data: mysql_cur.execute(sql, line)` | 几十万行导入极慢；ExpertMode 只是同一逻辑的慢路径 | 2.0 不做 MySQL；交换格式用 `csv` 批量写 |
| 15 | S2 | **无错误处理 / 裸 except** | `basicTool.py:56-57` `except Exception: pass`；`GetName` 用 `bytearray(blob)[1]` 解析 protobuf 无边界检查（`:53-55`）；`GetWXID` `row[2].decode("utf-8")` 假定非空（`:34`） | 静默降级成 wxid / 整次运行抛 traceback 给用户 | 适配层所有错误 → `SourceError`（中文 + 下一步建议）；warnings 收集坏行 |
| 16 | S2 | **硬编码路径与 MySQL 口令** | `sqlInit.py:6` `user='wechat', passwd='123456', db='wechat'`；`../../data`、`../../output`、`../../geodata`；`run.bat` 需从根目录跑 | 换目录即坏；把作者本地数据库口令写进源码 | `Path` 参数化，无绝对路径；WIF 输出目录显式 `--out` |
| 17 | S2 | **MySQL 双实现、无迁移** | `toMySQL.CreateTable` 每次 `DROP TABLE IF EXISTS`（`:293-306`）；`GetAllChatrooms` 先遍历再逐表 `COUNT` | 同一数据两套实现、漂移；重跑就毁库 | 单一 `Dataset` → `analyze` 管线；`weanalyse export` WIF 可重复生成 |
| 18 | S3 | **没测试、没类型、没文档同步** | 无 tests/CI；0 类型标注；README 仍写“微信在 iOS 中的数据库未被加密”（2019 年认知） | 无法回归；文档误导 | `pytest` 覆盖 4 源 + 指标 + 报告 + CLI；docs 重写 |
| 19 | S3 | **输出即聊天原文，无匿名化** | `TimeSlice`、`MostDay`、`Lonelydude` 把消息正文写 TXT（`basicData.py:275`、`318`；`usageAnalyse.py:148-152`） | 分享即泄密 | `--anonymize` 稳定替换 + 报告隐私声明 + 全本地 |
| 20 | S3 | **pyecharts 0.5.11 旧 API 锁死** | 62 处 `is_*` 关键字（`is_datazoom_show`、`is_label_show`、`is_random`…）；`Bar("title")`、`pie.add(...)`、`.render(path=...)`；`from pyecharts import configure`；`pyecharts_snapshot` import | 依赖十年未升级的 API；无法升级现代 Python/ECharts；无移动端/打印/可访问性 | 去掉 pyecharts；直接内嵌 ECharts 6.x（`4.1-4.2`） |
| 21 | S3 | **依赖无锁 + run.bat 升级工具链** | `run.bat` 逐条 `pip install --upgrade`（只有 pyecharts 锁版本） | “今天能跑明天就坏”的典型 | `pyproject` 运行期仅 `jieba`；ECharts 本地内嵌；`doctor` 自检 |

补充（同级别的小问题，不单独占表）：

- `ExpertMode/wordcloudAnalyse.py:35` 的 `counter2` 未定义 → `WordCloudSingle` 走到该分支必 `NameError`。
- `ExpertMode/timeAnalyse.py:9` 等 import `make_a_snapshot` 却从不调用；`ExpertMode` 没有统一入口（`__main__` 里全是被注释的调用）。
- `README.md` 用 2019 年的 `i.loli.net` 图床；开头“所有在用 Windows 电脑的 iOS 用户”与“安卓就没这么好运了”已过时。
- `README` 的流程是 iTunes → iTools → 手工从 `/var/mobile/Applications/com.tencent.xin/Documents` 找 `DB/MM.sqlite`：该路径对应 iOS 8 之前的沙盒布局（见 `2.2`）。
- `AutoRun` 用 `os.mkdir(outputdir)` 而不是 `mkdir(parents=True, exist_ok=True)`；`autoRun` 依赖 `data/` 已存在。
- 数据只取「好友」做消息类型饼图，群聊只做排行 → 没有任何一张图回答“全年总趋势”（时间轴图只是 Top10 单聊的 id 折线，不是条数趋势）。

### 1.7 1.0 的可继承资产

**【事实】** 以下 1.0 的知识在 2.0 中仍有用：

1. **iOS 旧表的映射约定**：`Chat_<md5(wxid)>`；`dbContactRemark` blob 的旧版布局 `blob[1]=长度, blob[2:2+len]=UTF-8 名称`（`basicTool.GetName`, `:53-55`）——这是 `legacy-ios` 适配与 `demo` 合成数据要兼容的格式（CONTRACT `2.1`）。
2. **维度词表**：总消息/收发/平均长度/撤回/表情/消息类型/群聊排行/日历/时频/词云/“未回复”——2.0 以更严谨的口径继承了其中的**时间、关系、内容**三类，但删掉了“撤回率”“未回复”“地理词频”等不可靠或低价值指标（见 `5.3`）。
3. **“年度”叙事**：1.0 的核心卖点就是“一年”，只是没有真的把它讲成一个故事。

**【建议】** 旧代码应作为档案保留（`archive/legacy-2019/`），不迁移其实现；只在 docs/migration.md 中说明功能映射；演示数据用 `weanalyse demo` 新合成，不用旧 `Chat_…` id。


---

## 2. 2025–2026 微信聊天记录数据获取现状

### 2.1 先定边界：4 类已导出文件 + 1 类可选本机直读

**【事实】** 微信客户端把聊天记录保存为本机 SQLite（或其加密形态）；官方没有提供“导出为 CSV/JSON 给第三方分析”的接口。想要做分析，有三条办法：

1. 用社区工具在**自己的电脑**上读取/解密本地数据库并**导出**成 HTML/JSON/CSV/TXT/Excel；
2. 用微信官方“聊天记录迁移与备份”把数据迁到另一台设备（或外部存储），但产物仍是微信自己的格式，不是分析友好的交换格式；
3. **（2026-12-23 新增）** 在本机已登录 Windows 微信 4.x 的前提下，用可选第三方只读组件 `wechatauto-replica` 直接读取本机数据库（`wechat4`，见 §2.6）。

**【建议】** WeAnalyse 自身不自研解密、不写微信内存、不 Hook、不提供绕过加密教程；默认 4 类文件适配器只读你已导出的文件；可选的 `wechat4` 直读由第三方组件完成密钥读取与解密（仅限本人已登录的本机账号），WeAnalyse 只查询其明文 workdir 并在本机分析与出报告。

**五类输入与格式名（CONTRACT `2`，必须逐字一致）：**

| 格式名 | 来源（谁产生） | 典型输入 | 现代适用性 |
|---|---|---|---|
| `wechat4` | 本机已登录的 Windows 微信 4.x（`wechatauto-replica` 直读） | `xwechat_files` 根 / 账号目录 / `db_storage` / `Backup\<wxid>`（自动转同账号） | **当前首选（2026-12-23 起）**；需可选依赖 `.[wechat4]` |
| `wda-json` | WeChatDataAnalysis 的聊天 JSON 导出 | ZIP / 目录 / 单个 `messages.json` | 有导出文件时用；Windows/macOS 微信 4.x |
| `wechatmsg-csv` | WeChatMsg / MemoTrace 的 CSV 导出 | 目录下多个 `*.csv` / 单个 CSV / ZIP | 兼容老用户与旧版 3.x 工作流 |
| `legacy-ios` | 旧版 iOS 的 `MM.sqlite` + `WCDB_Contact.sqlite` | 目录或 `MM.sqlite` 路径 | 只服务**已经拿到**的历史数据 |
| `weanalyse` | WeAnalyse 自己的 WIF（`weanalyse export` 产出） | `manifest.json` + 两个 CSV / 单条内联 CSV | 可复现、可匿名、可再导入 |

> 格式自动识别由 `weanalyse inspect <path>` 或 `weanalyse report <path>` 的 `--format auto` 完成；不确定时用 `--format` 显式指定。

### 2.2 iOS：iTunes/Finder 备份、加密现状与“旧明文路径”为什么过时

#### 2.2.1 旧指南的真实路径（2019 年）

1.0 的 `README.md` 让用户：iTunes 备份 → iTools 打开备份 → 复制 `/var/mobile/Applications/com.tencent.xin/Documents` → 取其中 `<md5>/DB/MM.sqlite` 与 `WCDB_Contact.sqlite`。

**【事实】** 这个路径属于 **iOS 8 之前**的应用沙盒布局；现代 iOS 的应用数据在 `/var/mobile/Containers/Data/Application/<随机 UUID>/…` 下，UUID 每次安装都不同（社区文章也这样描述：<https://juejin.cn/post/7717617856900923430>，访问 2026-12-23）。此外：

- **备份机制变了**：macOS 10.15 Catalina 起 Finder 取代 iTunes 做本地备份（1.0 README 成文时还是 iTunes；XDYB 项目也记录了这一变化，<https://github.com/XDYB/WeChat-Data-Analysis>，访问 2026-12-23）。本地备份目录在 Apple 支持文档 `Locate and manage backups…` 有说明（<https://support.apple.com/en-us/108809>）。备份内的文件以哈希名存放、由 `Manifest.db` 索引，不再是可直接浏览的目录树。
- **备份可能被加密**：如果用户在 iTunes/Finder 勾选“加密本地备份”，整个备份用备份密码加密，且钥匙串内容只有在加密备份里才完整可用（Apple Platform Security：<https://support.apple.com/guide/security/keybags-for-data-protection-sec6483d5760/web>；备份方式：<https://support.apple.com/en-us/108366>）。旧 iTools 流程没有处理“加密备份 + 密码”的步骤。
- **数据库布局也变了**：近年公开材料显示 iOS 微信的聊天库已是多个库 / 多个分片（例如 2025 年一篇法律技术文章称位于 `Documents/<wxid-md5>/DB` 的 `message_{序号}.sqlite`，<http://mp.weixin.qq.com/s?__biz=MzA5NTkyMzY5NQ==&mid=2651633563&idx=1&sn=3b228df4adb6898526a578e00c6a6601>，访问 2026-12-23）。这与 1.0 只认 `MM.sqlite` 的假设不一致。

#### 2.2.2 加密现状：公开资料互相矛盾，不能作为产品假设

| 来源 | 说法（原文大意） | 访问日期 |
|---|---|---|
| Belkasoft, `WeChat. The Forensic Aspects…` | iOS 的 `MM.sqlite` “is usually unencrypted”（通常未加密） | 2026-12-23 |
| 大成研究（微信公众号，2025 年法律技术文章） | iOS 的“消息数据库未加密”，位于 `…/DB` 的 `message_{序号}.sqlite` | 2026-12-23 |
| XDYB `WeChat-Data-Analysis`（Mac 微信） | 备份后是“加密的 `*.db`”，需 `sqlite3_key` 取 key 后打开；路径含 `Message/msg_0.db` | 2026-12-23 |
| 掘金《微信聊天记录到底存在哪？…》 | iOS 主库早期叫 `MM.sqlite`；`EnMicro.db` 是 SQLCipher 加密，普通方式打不开 | 2026-12-23 |

**【推断】** “iOS 数据库到底加不加密”取决于微信版本、iOS 版本和数据副本：旧教程的“明文 MM.sqlite”至少已经不能代表 2025–2026 的普通用户环境。我们**不把任何一方说法作为产品前提**。对 WeAnalyse 的含义很简单：

- `legacy-ios` 适配器只负责“用户已经拿到了旧 `MM.sqlite` 与 `WCDB_Contact.sqlite`”的情况；它不会、也不能从 iPhone 备份里找密钥。
- 现代 iPhone 用户的**推荐路径**是：把聊天记录**迁移到 Windows 电脑上的微信 4.x**，再按 `2.3` 用 WeChatDataAnalysis 导出 JSON。这是在一个自己能正常登录、能看到完整聊天记录的客户端上做“导出”，不需要对 iPhone 备份做解密。
- 不推荐、也不承诺“从加密的 iTunes 备份直接抽取”能成功。若用户坚持，属于其他取证工具的领域，超出 WeAnalyse 范围。

#### 2.2.3 2025 年微信官方备份能力更新（值得写进指南，但不是分析格式）

**【事实】** 2025-07 多家媒体报道微信更新“聊天记录迁移与备份”：手机微信可以把聊天记录备份到 U 盘 / 移动硬盘等外部存储设备；迁移也可从另一台手机或其他设备导入、或导出到电脑 / 另一台手机 / 平板（光明网转载：<https://m.gmw.cn/2025-07/05/content_1304075569.htm>、<https://m.gmw.cn/2025-07/06/content_1304075962.htm>，访问 2026-12-23）。入口是“微信 → 我 → 设置 → 通用 → 聊天记录迁移与备份 → 备份与恢复”。

**【推断】** 这是**微信自己的加密备份**，没有公开的第三方解析 schema，不能直接喂给 WeAnalyse；它的价值是：给没有电脑的 iPhone 用户一个“先把数据保住”的办法，以及“迁移到电脑”为 WDA 路线铺路。

### 2.3 Windows 微信 4.x：目录结构、加密、解密现状与工具生态

#### 2.3.1 数据目录与结构（以能读到的材料为准）

**【事实】** 微信 4.x 的数据在 `xwechat_files` 下（4.1 起数据目录可能被用户改到自定义盘符；以微信“设置 → 文件管理”显示的为准）。典型结构：

~~~
C:\Users\<你>\Documents\xwechat_files\<wxid>_<数字>\
├── db_storage\
│   ├── contact.db                 # 联系人
│   ├── session.db                 # 会话
│   ├── message\
│   │   ├── message_0.db … message_9.db   # 聊天消息，按分片存放
│   │   └── message_resource.db 等
│   ├── biz_message_0.db …         # 服务号消息（另有表）
│   ├── media_0.db … / sns.db 等   # 媒体索引、朋友圈等
│   └── ...
└── ...
~~~

证据：`wechatauto-replica` 的 PyPI 描述（“`xwechat_files/<wxid>/db_storage/`（contact.db、message_*.db、media_0.db、sns.db …）”，<https://pypi.org/project/wechatauto-replica/1.2.6/>）；社区研究文档列出 `db_storage/message/message_0.db ~ message_9.db`（<https://github.com/ZedeX/weixin-decrypte-script/blob/main/WEIXIN_DECRYPT_GUIDE.md>、<https://github.com/NinjaSln-labs/wxlocal/blob/main/docs/WECHAT_4.1.13_RESEARCH.md>）；WDA 的 macOS 文档同样用 `…/db_storage/message/message_0.db`（<https://github.com/LifeArchiveProject/WeChatDataAnalysis/blob/main/docs/macos-wcdb-key-capture.md>）。**以你本机 WDA 里显示的路径为准**，不同微信小版本可能有差异。

**【事实】** 这些库是 **SQLCipher 加密的 SQLite**（wechatauto-replica 称 SQLCipher 4，每库 32 字节 key 位于 `Weixin.exe` 进程内存；上述 WDA 文档、WDA 的“数据库解密”定位亦然）。**消息按 `message_N.db` 分片**，每个会话在库里是一张 `Msg_<md5>` 表（wechatauto-replica 的 1.2.6 changelog 举了实例：200 个会话表里 54 个跨多片；20008 组 `(会话, local_id)` 同时命中多个分片）。因此在源数据里 **`local_id` 不是全局唯一键**。2026-12-23 核对 [WDA 上游源码](https://github.com/LifeArchiveProject/WeChatDataAnalysis) 时，其 JSON 使用复合 `id`：`"{db_stem}:{table_name}:{local_id}"`。上游未提供再分发许可，本仓库不保存该源码快照。

> **对适配层的启示（已写进 `wda-json` 的实现取向）**：消息去重/排序不要依赖 `localId`；跨分片合并时以 WDA 的 `id`（或 `serverId`）为准，缺失时用 `(conversation, createTime, sender, content, localId)` 的稳健指纹。会话 ID 用 `conversation.username`，没有时用 displayName。

#### 2.3.2 解密 / 密钥现状：第三方做，WeAnalyse 不自研

**【事实】** 4.x 数据库不能直接拿 `sqlite3` 打开，需要 SQLCipher key。WDA 提供本地解密流程；其 macOS 文档记录了 Apple Silicon + 微信 4.1.12（build 269341）验证、社区 4.1.13 反馈等（“不保证对未来微信版本持续兼容”，README 免责声明）。Windows 侧 WDA 依赖 `wx_key`、`pymem`、`pefile` 等（`pyproject.toml`，见仓库 <https://github.com/LifeArchiveProject/WeChatDataAnalysis>，访问 2026-12-23）。

**【建议】** 这部分只作为“用户选 WDA 时应知道的前提”写进 `data-sources.md`：

- 由 WDA 在自己的电脑上完成（用户本人登录、本人数据、本人操作）；
- WeAnalyse 不提供密钥提取教程，不接受“密钥/解密后的数据库路径”作为命令行参数（`wechat4` 例外：由用户安装的可选第三方 `wechatauto-replica` 自行取密钥，WeAnalyse 没有密钥参数）；
- 4 个**文件适配器**只认已经导出的 JSON/CSV/SQLite 旧文件/WIF；另见 §2.6 的 `wechat4` 本机直读。

#### 2.3.3 工具生态（2026-12-23 快照）

| 项目 | Stars | 最近活跃（push） | 定位 / 与 4.x 的关系 | 许可 | 来源 |
|---|---:|---|---|---|---|
| **WeChatDataAnalysis**（LifeArchiveProject） | **4,749** | **2026-12-23**（当天仍有提交）；2026-12-16 提交把桌面端版本升到 2.10.2 | 微信 4.x 数据库解密 + 浏览 + 搜索 + 聊天/朋友圈/收藏等 **10 类内容导出**（HTML/JSON/TXT/Excel）+ **年度总结**；Windows/macOS（官网称还有 Linux 版） | GitHub API `license=null`，仓库无 `LICENSE`（有 `THIRD_PARTY_NOTICES.md`） | <https://github.com/LifeArchiveProject/WeChatDataAnalysis> |
| **WeChatMsg**（LC044，即 MemoTrace） | **42,380** | 2025-12-30 | 提取微信聊天记录并导出 HTML/Word/CSV/Excel、看报告；README 明说“此项目很久没有（也不会）更新了”；当前仓库根目录仅剩 `doc/` 与 `readme.md`（API `root_files`）；README 里有 2024 年度报告预览（`memotrace.cn/2024/single/`） | README 称 MIT；GitHub API `license=null` 且无 `LICENSE` 文件 | <https://github.com/LC044/WeChatMsg> |
| **AnnualReport**（LC044） | 370 | 2025-03-13 | 年度报告模板（2023/2024；单人/双人）；**数据写在 `getData.js` 手工维护**，需 Node 20 构建；不是自动分析管线 | MIT | <https://github.com/LC044/AnnualReport> |
| **WeChat-Annual-Report-Generation**（Jintian-JTST） | 56 | 2026-04-03；v1.0.0 2025-12-28 | CSV → 年度报告（`step1_analyze.py` → `report_data.json` → `step2_render.py` → 单个 `Final_Report.html`）；README 明说**必须微信 3.x**、4.x 无法导出 | MIT | <https://github.com/Jintian-JTST/WeChat-Annual-Report-Generation> |
| **wechat-analyzer**（xiaciyiding24） | 1 | 2026-12-21（创建 2026-12-14） | 面向 Agent 的本地分析技能：话题地图、情感、MBTI/大五人格、关系健康度、隐私扫描、群聊分析、RAG/预测；支持粘贴文本与 6 平台导入；单文件离线 HTML；README 自称 272 测试 | MIT | <https://github.com/xiaciyiding24/wechat-analyzer> |
| **PyWxDump**（xaoyaoo） | 9,602 | 2025-10-20 | **已删库**：README 称收到微信官方律师函，移除全部代码与提交历史，仅留移除通知 | API `license=null` | <https://github.com/xaoyaoo/PyWxDump> |
| **wx-dump-4j**（xuchengsheng） | 2,738 | 2025-03-24；v1.1.0 | Java/Spring 的微信数据分析（好友数、群数、15 天消息统计、近月互动 Top10、词云、朋友圈历史等）；README 未提 4.x；仅 Windows | MIT | <https://github.com/xuchengsheng/wx-dump-4j> |
| **WeAnalyse 1.0** | 23 | 2020-03-01 | 本案审计对象 | GPL-3.0 | <https://github.com/ContrapunctusXIV/WeAnalyse> |
| wechatauto-replica（PyPI） | — | 2026-10-09（v1.2.6） | 微信 4.x **自动化/读取**库（不是导出 GUI）；给出 `message_0..4.db` / `Msg_<md5>` / 分片 local_id 冲突等一手结构说明 | 见 PyPI | <https://pypi.org/project/wechatauto-replica/1.2.6/> |

> Stars / forks（完整）：WeChatMsg 42,380 / 5,427；WDA 4,749 / 1,472；PyWxDump 9,602 / 1,762；wx-dump-4j 2,738 / 445；AnnualReport 370 / 81；WeChat-Annual-Report-Generation 56 / 9；wechat-analyzer 1 / 0；WeAnalyse 23 / 4。全部来自 GitHub REST API `https://api.github.com/repos/<owner>/<repo>`，2026-12-23 匿名读取；未编造。
>
> memotrace / 派生仓：搜索还能看到 `shixiaogaoya/MemoTrace`、`binary2010/WeChatMsg-2025` 等声称“支持微信 4.0”的 fork；这些**不是原仓**，本次未做代码级验证，不写进推荐路径，只作为“社区仍在尝试延续 MemoTrace”的旁证。

**【推断】** 生态的格局很清楚：

- **4.x 时代最活跃、功能最完整的是 WeChatDataAnalysis**，且它提供 **JSON** 导出 —— 这是 `wda-json` 适配器存在的最强理由。
- WeChatMsg/MemoTrace 的历史影响力最大（42k stars），但原仓已经停更，4.x 用户会更多依赖 WDA 或 fork；CSV 适配仍需保留，因为大量旧导出、旧用户和 fork 产物都是这种格式。
- 做解密/读取的工具风险高（PyWxDump 的律师函）；**WeAnalyse 不自研解密**：文件分析只用已导出文件，需要“直接读本机”时也只通过可选第三方 `wechatauto-replica`（懒导入，见 §2.6）。

#### 2.3.4 WeChatDataAnalysis JSON 的实际形状（源码核对）

2026-12-23 核对 [WDA 上游](https://github.com/LifeArchiveProject/WeChatDataAnalysis) 的 `chat_export_service.py` 后，记录以下字段作为 `wda-json` 适配器的实现依据：

- 顶层：`schemaVersion: 1`、`exportedAt`、`account`、`conversation: {username, displayName, avatarPath, isGroup}`、`filters: {startTime, endTime, messageTypes}`、`messages: [...]`。
- 消息对象（节选）：`id`（`db_stem:table_name:local_id`）、`localId`、`serverId`、`createTime`（epoch 秒）、`createTimeText`（`YYYY-MM-DD HH:MM:SS`，无时区）、`sortSeq`、`type`（数字 local type）、`renderType`（字符串）、`isSent`（bool）、`senderUsername`、`conversationUsername`、`isGroup`、`content`、`title`、`url`、`from`、`emojiMd5`、`voiceLength`、`quoteContent`、`amount`、`locationPoiname` 等。
- 源码里出现的 `renderType`：`text`、`system`、`image`、`voice`、`video`、`emoji`、`link`、`location`、`quote`、`transfer`、`voip`（`chatHistory` / 小程序等也由代码分支处理；CONTRACT `2.2` 给了完整映射表）。
- 导出打包：JSON ZIP 里是 `manifest.json`、`report.json`、若干 `conversations/<名字或有编号的目录>/messages.json` 以及媒体文件。**WeAnalyse 的 `wda-json` 必须能读 ZIP / 目录 / 单个 messages.json**，不能要求用户手工解压。

### 2.4 macOS 与 Android 简况

**macOS**

- WeChat 4.x for Mac 的数据也在 `~/Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/xwechat_files/<account>/db_storage/message/message_0.db` 这一类路径下；WDA 支持 macOS，并有一份 WCDB 密钥捕获文档（<https://github.com/LifeArchiveProject/WeChatDataAnalysis/blob/main/docs/macos-wcdb-key-capture.md>、`docs/MACOS_KEY_CAPTURE.md`，访问 2026-12-23；文档自述在 Apple Silicon / 微信 4.1.12 build 269341 上验证，社区对 4.1.13 有反馈）。
- **对 WeAnalyse**：macOS 用户同样走“WDA 导出 JSON → `wda-json`”，不需要单独适配器；旧 Mac 微信的 `msg_0.db` 等不是我们能直接读的格式。

**Android**

- Android 微信 8.0.x 使用 WCDB（SQLCipher 定制版）加密的 `EnMicroMsg.db`。可查到的社区做法需要 **Root + LSPosed**（例：`kktwo2923-creator/wxkey`，仅 Android 10+、微信 8.0.x，测试 8.0.80，<https://github.com/kktwo2923-creator/wxkey>，访问 2026-12-23）——门槛高、风险大，**不适合普通用户，也不是 WeAnalyse 的数据源**。
- **推荐路径**：Android 手机用微信官方“聊天记录迁移与备份”把记录迁移到 **Windows 电脑上的微信 4.x**，再走 WeChatDataAnalysis JSON。这与 iPhone 用户的推荐路线一致，只是源设备不同。
- 历史“安卓就没这么好运了”的旧 README 说法已过时：现在有官方迁移到电脑，以及 WDA/macOS 的路径。

### 2.5 隐私与法律边界

**不要把“个人使用”当作任意处理他人数据的通行证。** 以下为研究笔记，不构成法律意见。

| 依据 | 要点 | 对 WeAnalyse 的含义 |
|---|---|---|
| 《中华人民共和国个人信息保护法》（2021-08-20 通过，2021-11-01 施行）<http://npc.gov.cn/npc/c2/c30834/202108/t20210820_313088.html>（访问 2026-12-23） | 第 72 条：自然人因**个人或者家庭事务**处理个人信息的，不适用本法；第 10 条禁止非法收集、使用、加工、传输他人个人信息；敏感个人信息（第 28 条）需特定目的和严格保护 | 只处理**本人**或已获明确授权的数据；不采集、不上传、不共享；报告中说明“本报告仅供本人回顾” |
| 《个人信息保护法》第 6 条（最小必要） | 处理个人信息应具有明确、合理的目的，与处理目的直接相关，采取对个人权益影响最小的方式，不得过度收集 | 不收集手机号/账号/设备指纹；只读用户指定的本地路径；不建立账号、不联网 |
| 微信软件许可及服务协议 / 平台规则（用户与腾讯之间的合同） | 非官方工具、逆向/自动化可能违反平台规则；账号风险由用户承担 | 我们在文档里明确：WeAnalyse 是**离线分析器**，不修改微信数据、不登录、不注入；用户需自行评估所用导出工具 |
| PyWxDump 律师函事件（2025-10-20） | 项目 README 称收到微信官方律师函后**删除全部代码与提交历史**，<https://github.com/xaoyaoo/PyWxDump> | 不内置、不分发、不指导“解密/密钥提取”；把数据获取交给用户自行选择的成熟工具，并写明只用于本人数据 |

**【建议】的落地清单（GOALS `5` 隐私）**：

1. 全流程本地：无网络请求、无遥测、无 CDN、无外部字体（浏览器 file:// 即可打开）。
2. 不登录、不写回微信、不读取任何未指定路径。
3. `--anonymize`：联系人/群/公众号/发言人做**稳定替换**（好友 01、群聊 01、成员 01…），报告内不出现原名残片；导出 payload 也脱敏（`weanalyse export --anonymize`）。
4. 报告底部与 `methodology.privacy` 写明：数据从哪里来、只在本机处理、不回传；并提示分享前用 `--anonymize`。
5. 文档不写“教你怎么解密”；数据源指南只写“用哪个成熟工具、去哪下载、点哪些界面、注意什么权限/合规”。
6. 不制造“心理画像/MBTI/情感诊断”等结论（竞品 wechat-analyzer 有这类功能，我们明确不跟——无依据、易伤人、违背“可复核的描述性统计”原则）。

### 2.6 2026-12-23 用户补充需求与实测：直接读本机微信 4.x（`wechat4`）

> 本节是 task-10 的补遗，与 CONTRACT §2.6 对应。它**修订**了 2.1 的边界：WeAnalyse 仍然**不自研**解密/密钥算法，但当用户在本机登录了微信 4.x 时，可以通过**可选第三方组件**直接读取本机数据库并生成报告。

#### 2.6.1 用户需求与实测结果

- **【事实】** 2026-12-23 用户新增要求：“直接解析当前电脑微信数据”。本机微信 4.x 的 `xwechat_files\<账号>\db_storage`（SQLCipher 4 加密）可被第三方只读库 **`wechatauto-replica 1.3.0.13`** 的 `WeChatDB` 读出；`xwechat_files\Backup\<wxid>` 只有 RMFH 元数据。
- **【脱敏说明】** 规模样本只用于确认适配器的性能与内存需求；公开研究不记录真实账号、精确会话 / 消息数量、个人时间跨度或分片文件大小。
- **【推断】** 大规模历史数据说明：报告/统计必须一次加载、单遍聚合，不能逐条 SQL；“按年份过滤”是必需的（`--from/--to`）。

#### 2.6.2 Backup 路径为什么不能直接解析

- **【事实】** `xwechat_files\Backup\<wxid>\` 里只有 RMFH 元数据文件 `roam_device_info.dat`、`alt_name.dat`、`backup.attr` 与空 Media 目录；**没有 ChatPackage**，也没有可当数据库用的文件。
- **【事实】** WeChat 4.x 的备份包由**手机端密钥**加密，PC 端不能直接还原/解密（Lead 实测结论；与 CONTRACT §2.6 一致）。
- **【建议】** `wechat4` 适配器**接受** Backup 路径，但只作为“发现同账号 db_storage 的线索”：在 `xwechat_files` 下找同前缀的账号目录（如 `wxid_…_59c9`），找到就改用它的 `db_storage` 并写 warning；找不到就抛 `SourceError`，说明“Backup 是 RMFH 加密元数据，不能直接解析”。**用户文档要明确：不要把 Backup 当数据库。**

#### 2.6.3 直读的实现边界（与 CONTRACT §2.6 对齐）

1. **不自研解密**：WeAnalyse 的 `wechat4` 适配器**懒导入**可选依赖 `wechatauto`（`wechatauto-replica>=1.3.0.13`），由它用 `ReadProcessMemory` 从**当前登录的 Weixin.exe 进程**读取 SQLCipher 密钥并解密到 workdir 明文库；WeAnalyse 只查询这些明文 SQLite（`message__message_*.db` 等）。WeAnalyse 自己的代码不调用 `ReadProcessMemory`。
2. **可选依赖不污染主路径**：只在加载 `wechat4` 时懒导入；缺失就抛 `SourceError` + `pip install -e ".[wechat4]"` 提示。其他四种文件适配器不需要 `wechatauto`。
3. **输入路径归一化**：接受 (a) `xwechat_files` 根、(b) 账号目录（含 `db_storage`）、(c) `db_storage`、(d) `Backup\<wxid>`（转同账号 `db_storage`，warning）；`--format` 的 choices 增加 `wechat4`；检测：目录含 `db_storage` → `wechat4`。
4. **读取性能**：不 `load` 全量 210 万条；在 `db.workdir` 的明文 SQLite 上按 `create_time BETWEEN ? AND ?` 查 `Msg_%` 表；`--from/--to` 在 SQL 层过滤（CLI `report` **与 `inspect`** 都要把 `--from/--to/--timezone` 传给 `load_dataset`）。
5. **发送者**：`real_sender_id` 必须用**消息所在分片**的 `Name2Id` 解析（wechatauto 1.2.x 曾全局解析导致发送者错位；1.3.0.13 已修）；`sender_username == db.wxid` → self；群聊文本可能带 `<sender>:\n正文` 前缀，要剥离；展示名优先 `db.get_nickname`，解析不到退回前缀；单聊他人 = 会话名；system = 系统。
6. **内容**：`message_content` 可能是 zstd 压缩（`WCDB_CT_message_content == 4`）→ `row_factory=sqlite3.Row` + `db._export_row(row, MSG_TYPE_NAMES)` 取 readable content；私有接口失效 → 降级 `db.get_messages(user, limit, offset)` 分页 + warning。
7. **类型**：CONTRACT §2.6 的 local_type 表（1 text、3 image、34 voice、43 video、47/11000 sticker、48 location、50 call、10000 system、42/66 card、49 link、244813135921 quote、…、其余 → other，再按 `<appmsg>` / `<img` 特征兜底）；记录 `type_code` 分布便于确认未知类型。
8. **隐私**：只读本人已登录账号；全程本地；不下载媒体；不上传；不写回；报告/JSON 落本地 outputs/；**真实数据报告不入库**。

#### 2.6.4 对前文结论的修订（重要）

- 把“WeAnalyse 只读 4 种已导出格式”改为：**读 5 种**（`legacy-ios` / `wda-json` / `wechatmsg-csv` / `weanalyse` / `wechat4`）。前 4 种仍是文件适配器；`wechat4` 是可选的本机直读。
- 推荐路径顺序：**① 本机 Windows 微信 4.x 直读（`wechat4`）→ ② WeChatDataAnalysis JSON（`wda-json`）→ ③ WeChatMsg CSV（`wechatmsg-csv`）→ ④ 旧 iOS（`legacy-ios`）→ ⑤ WIF（`weanalyse`）**；iPhone/Android 先把记录迁到 Windows 微信 4.x，再走 ①/②。
- “不内置解密、密钥提取、内存扫描”的表述要更精确：**不自研解密算法、不写微信内存、不提供绕过加密教程**；`wechat4` 的密钥读取由用户自行安装的第三方 `wechatauto-replica` 完成，仅在本人已登录的电脑上有意义。这条边界需同步进 README/架构/迁移文档（Lead 负责），本文件只作研究依据。
- 仍 **不做**：他人的数据、远程/云端上传、对非本机已登录微信的数据采集。

#### 2.6.5 版本对照与风险
