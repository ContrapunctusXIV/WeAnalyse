# WeAnalyse 1.0 → 2.0 迁移指南

> 版本：2.0.0 · 维护日期：2026-12-23
> 配套：[GOALS.md](./GOALS.md) · [research.md](./research.md) · [architecture.md](./architecture.md) · [data-sources.md](./data-sources.md)

本文给两类人看：

- **手里有 1.0 时代旧数据 / 旧输出的用户**：`MM.sqlite` 还能不能用、以前那些图表去哪了、哪些数字变了；
- **读过 / 改过 1.0 代码的贡献者**：哪些实现被继承、哪些被删除、为什么。

## 0. 一分钟结论

1. **旧数据不用重导**：老 iOS 的 `MM.sqlite`（含 `Chat_<32位hex>` 表）仍可用 → `--format legacy-ios`；同目录带 `WCDB_Contact.sqlite` 时还能恢复联系人备注。
2. **旧代码只存档、不维护**：`SimpleMode/`、`ExpertMode/` 与 1.0 的 `run.bat` 已整体移入 [`archive/legacy-2019/`](../archive/legacy-2019/README.md)（旧脚本现名 `run-2019.bat`）；仓库根现在的 `run.bat` 是 2.0 的 Windows 薄包装，等价于 `python -m weanalyse %*`。
3. **旧输出不会自动迁移**：以前生成的 29 个 HTML / TXT / PDF 仍能原样打开（如果还在），但 WeAnalyse 2.0 不读取、不更新它们，也不会再生成同样的文件。
4. **数字会变**：2.0 修了 1.0 的日期截断、时区与统计口径问题，并统一了「非系统消息」等定义；用新工具重跑会得到与 2019 年脚本**不同的数字**，这是修正，不是回退。
5. **用法换了一条命令**：`weanalyse report <数据路径> --out <报告.html>`；从零开始看 [README](../README.md)。

> **2.0 新增、1.0 没有的**：`wechat4` 本机微信 4.x 直读、`--anonymize`、`--save-json`、`--timezone`、`inspect` / `export` / `doctor`、WIF 交换格式、单文件年度特刊、6 类高光卡、方法论章节、`wechatauto-replica` 可选依赖。

## 1. 先看：1.0 的入口与产物去了哪

| 1.0 里的东西 | 2.0 的状态 | 现在应该用什么 |
| --- | --- | --- |
| `SimpleMode/autoRun.py`（唯一端到端入口）| 归档：`archive/legacy-2019/SimpleMode/` | `weanalyse demo` / `weanalyse report SOURCE` |
| `ExpertMode/`（MySQL 流程 + 地理 / 撤回率等）| 归档：`archive/legacy-2019/ExpertMode/` | 无直接对应；`weanalyse export` → WIF |
| 1.0 的 `run.bat` | 原文归档为 `archive/legacy-2019/run-2019.bat`（不再维护，路径已失效）；根目录 `run.bat` 已重写为 2.0 薄包装 | `python -m pip install -e .` → `weanalyse ...`（或 `run.bat demo` / `run.bat report SOURCE ...`）|
| 旧 `README.md`（iTunes / iTools 图文教程）| 原文保存为 `archive/legacy-2019/README-2019.md` | 新 [README](../README.md) + [data-sources.md](./data-sources.md) |
| `data/MM.sqlite` + `WCDB_Contact.sqlite` | **仍是合法输入**（`legacy-ios`）| `weanalyse report "D:\old-ios\data" --format legacy-ios` |
| `outputs/` 里的 29 个 HTML / TXT / PDF | 不读取、不迁移；原文件是否保留由你决定 | 新的单文件 `weanalyse report` 输出；打印成 PDF 用浏览器 |
| 手工改的 special / custom 群名单、硬编码 id / 日期 | 已移除 | 无对应配置；分类只按 `@chatroom` / `gh_` / 联系人表推导 |

## 2. 功能对照矩阵

1.0 一次 `AutoRun()` 会串行生成 **22 个 HTML + 6 个 TXT + 1 个 PDF**（按 Top 10 群计；见 research.md §1.2）。2.0 把其中可靠的维度收进**一份报告**。

| 1.0 功能（落点 / 产物）| 2.0 对应 | 说明 |
| --- | --- | --- |
| 基础数据：好友数、群数、总发出 / 接收（`basicData.BaseData` → `基本数据.txt`）| 总览 8 个 KPI + `summary`；`conversations` 全量 | 收发按 `is_self`；其他类型分开计数；不再把撤回 / 未回复混进基础数据 |
| 消息类型分布，仅好友（`basicData.TypeAnalyse` → 饼图）| `content.types` → 消息类型环图 | 范围扩大到**所有非系统会话**（好友 + 群 + 公众号）；归一化枚举 16 种（`system` 单独计数，不进入类型环图）；不再只有 10 个数字类型 |
| 表情包排行（`basicData.MostEmoji` → `表情包数据.txt`）| `content.top_stickers`（sticker 消息描述）+ `content.top_emojis`（文字里的 `[..]` 表情）| 拆成「表情包」与「方括号表情」两榜；不再用 `md5=` 正则只数一种 |
| 群聊发出消息排名（`groupAnalyse.GroupRankingAll`）| `relations.top_groups` → 「群聊现场」| 按非系统消息量；`share` 分母为 `total_messages`；含 `participants` |
| Top 10 群各群内发言排行（`groupAnalyse.GroupRankingSingle` ×10）| `relations.group_speakers` → 「群内发言人榜」| 默认取 Top 3 群 × Top 8 发言人（含「我」），由 `--top` 控制总量；不再每群一个 HTML |
| 单聊消息总量排行（`basicData.RowAnalyse`）| `relations.top_contacts` → 「常联系的人」| 只取 friend 会话（无 friend 时退到 unknown）；默认 Top 10 |
| 深夜消息 01:00–06:00（`basicData.TimeSlice` → TXT 原文）| `summary.late_night_messages` + 时间篇章「深夜消息」| 口径改为 **00:00–05:59**（小时 0–5）；只保留聚合数字，不再导出聊天原文 |
| 消息最多的一天（`basicData.MostDay` → 两张 TXT）| `summary.peak_day` + 高光「消息最多的一天」| 统一统计所有非系统会话（1.0 只数单聊并硬编码排除了一个会话）|
| 未回复统计（`usageAnalyse.Lonelydude` → TXT 原文）| **不移植** | 1.0 的「未回复」只是「某天有发无收 / 有收无发」，不是逐条未回复；口径脆弱、易误读（见 §5）|
| 使用日历热力图 ×3（`usageAnalyse.UsageAll`）| `time.daily` → 日历热力图（1 张）| 发出 / 收到 / 全部合成一张逐日热力图；可在 tooltip 看每天总量 |
| 时频分布：星期 × 小时 × 5 分钟（`timeAnalyse.TimeAll`）| `time.hour_weekday` → 星期 × 小时热力图 | 粒度从 5 分钟收敛到 1 小时（7×24）；另补 24 小时分布与星期分布 |
| 消息总量走势（`timeAnalyse.RowLine` → matplotlib PDF）| `time.daily` / `time.monthly` → 月度趋势图（ECharts，可缩放）| 不再按 `id%20==1` 抽样，不再出 PDF；打印用浏览器 |
| 词云 ×4（`wordcloudAnalyse.WordcloudAll`）| `content.top_words` → 词云 + 词频条（1 组）| jieba 分词 + 明确过滤与停用词；`share` 分母 `word_tokens_total`；不再分 4 份 |
| 撤回率排行（`ExpertMode/baseAnalyse.BaseAnalyse`）| **不移植** | 只按「撤回消息」字符串计数，类型漂移 / 系统语义不可靠（见 §5）|
| 地理词频（`ExpertMode/geoAnalyse`）| **不移植** | 用分词去匹配省市区名，不是定位数据，还依赖外部 `geodata/data.sqlite`（见 §5）|
| MySQL 专家模式（`ExpertMode/toMySQL.py` → MySQL）| **由 `weanalyse export`（WIF）取代** | 无数据库服务、无口令、可 diff、可 zip；不再复制整套分析逻辑 |
| 时间筛选（2020-03-01 最后提交；`start_time/end_time`）| `--from` / `--to` / `--timezone`；不传则取数据实际日期 | 含端点；不再写死 2019；不再 `<= 00:00` 漏掉最后一天 |
| `run.bat` 自动装依赖 | `pip install -e .`；可选 extras | 运行期只依赖 `jieba`；不再每次 `--upgrade` 最新版 |
| 29 个分散文件 | **1 个自包含 HTML** | 封面 → 6 高光 → 总览 → 时间 → 关系 → 内容 → 方法；移动端 / 打印 / a11y |

## 3. 旧数据（`MM.sqlite`）还能继续用吗？

**能。** 2.0 保留并重写了 `legacy-ios` 适配器（`src/weanalyse/sources/legacy_ios.py`）。它不依赖旧代码，也不要求你重新导出。

### 3.1 需要的文件与命令

- 一个目录，至少含 `MM.sqlite`；可同目录带 `WCDB_Contact.sqlite`（联系人备注）。也可直接传 `MM.sqlite` 文件，或把它们压成 zip。
- 也支持 `examples/demo-ios/` 这样的合成目录（仓库自带，可直接试）。

```powershell
# 先看识别结果、条数、日期范围与 warnings
weanalyse inspect "D:\old-ios\data"
weanalyse inspect "D:\old-ios\data" --format legacy-ios --json

# 出报告（默认取数据自身日期范围；可显式限定 2019 年）
weanalyse report "D:\old-ios\data" --from 2019-01-01 --to 2019-12-31 ^
  --title "我的 2019 微信年度报告" --out "2019年度报告.html" --open

# 可选：转成 WIF 留档 / 匿名
weanalyse export "D:\old-ios\data" --out D:\old-ios\wif --anonymize
```

若 `--format` 不是 `legacy-ios`，或自动识别失败：显式加 `--format legacy-ios`。

### 3.2 兼容范围与保证

| 1.0 的约定 | 2.0 的处理 |
| --- | --- |
| `Chat_<32位hex>` 消息表 | 从 `sqlite_master` 枚举，只接受 `^Chat_[0-9a-fA-F]{32}$`，再用 `PRAGMA table_info` 适配列；不存在的表不猜 |
| 列 `Type`、`CreateTime`、`Message`、`Des` | 必须；大小写不敏感；缺列的表跳过并 warning |
| `Des == 0` → 自己 | 保持不变；其它值 → 收到；`Des` 无法解析 → `is_self=None` 并 warning |
| `WCDB_Contact.sqlite` 的 `Friend` 表 | 同样读取；`dbContactRemark` 的旧 protobuf 风格 blob 布局（`blob[1]=长度, blob[2:2+len]=UTF-8`）沿用 `basicTool.GetName` 的约定；解析失败回退 wxid |
| `wxid` → `md5` → `Chat_<md5>` | 相同映射；`@chatroom` → 群、`gh_` → 公众号、其余 → 好友；查不到 → unknown |
| 群聊消息 `fromusername="…"` / `wxid_xxx:\n内容` 前缀 | 优先 `fromusername`，否则按首个冒号切；wxid 映射成备注；未知 sender → 「未知」并 warning |
| 旧数字类型 1/3/34/42/43/62/47/48/49/50/10000/10002/1000 | 保留映射；未知数字先按内容特征（`<img`、`md5=`、`<appmsg` 等）兜底，再归 `other` 并 warning |
| 系统 / 撤回消息 | `kind=system`、`is_self=None`、`sender=系统`；`撤回` → `text="撤回消息"` |
| 15 个 special + 2 个 custom 账号名单、`Chat_<硬编码 md5>` | **不保留**；分类只按 `@chatroom` / `gh_` / 联系人表。不再把个人熟人关系写进代码 |
| 可写连接 / SQL 拼接 | 改为 `file:…?mode=ro` 只读 URI、参数化查询、表名白名单、每个库一次连接 |

### 3.3 旧数据上可能看到的变化（不是 bug）

- **名字可能变成 wxid**：没有联系人库、`dbContactRemark` 解析失败或发送者不在联系人表时，2.0 会保留 wxid 并（在可行时）warning，而不是猜。
- **某些旧数字类型归 `other`**：旧版 Type 数字会随微信版本变化；`inspect` 的 `types` 与 warnings 会告诉你有多少条归 `other`。
- **`is_self` 可能为 `None`**：`Des` 缺失 / 无法解析时不再强行当「收到」；这类消息计入总数与时间分布，但不计入 sent/received。
- **时间范围比以前宽**：1.0 的 `start_time = "2019-01-01"` 写死，`end_time` 还截在 00:00；2.0 默认用数据实际范围，且 `--to` 含整天（按 `Asia/Shanghai`）。
- **数字口径不同**：`total_messages` 不再等于 1.0 的「总发出 + 接收」（系统消息被剥离）；深夜、活跃天数、Top 榜的分母都按 [architecture §7](./architecture.md) 的统一定义。请以 `inspect` 与报告「方法与隐私」为准。

### 3.4 旧数据判不了的事

`legacy-ios` 只读**明文的旧 SQLite**。它不负责现代 iOS 的取数，也不解密任何东西；若旧 `.sqlite` 打不开 / 不是 SQLite，会得到中文错误而不是尝试破解。现代 iOS 的数据获取请走 [data-sources.md](./data-sources.md)。

## 4. 迁移步骤（旧用户照做）

1. **备份**：把旧的 `MM.sqlite` / `WCDB_Contact.sqlite` 复制到一个独立目录（例如 `D:\old-ios\data\`）。原目录保持不动。
2. **安装**：在仓库根目录 `python -m pip install -e .`（Python ≥ 3.11）；跑 `weanalyse doctor`，确认环境通过。
3. **先 inspect**：`weanalyse inspect "D:\old-ios\data"`。确认 `format` 是 `legacy-ios`、条数与日期范围合理，读一遍 `数据提示（warnings）`。
4. **出报告**：`weanalyse report "D:\old-ios\data" --from 2019-01-01 --to 2019-12-31 --out 2019年度报告.html --open`。
5. **要留档**：`weanalyse export "D:\old-ios\data" --out D:\old-ios\wif --anonymize`，之后 `weanalyse report D:\old-ios\wif --open`；可长期复用、换参数重渲染。
6. **对外分享**：在 `report` 加 `--anonymize`；报告会稳定替换联系人与群名。**正文里的手机号 / 地址不会自动去掉**，请先自己翻一遍再分享。

> 不想现在碰真实数据？先 `weanalyse demo --open` 看报告长什么样；`examples/demo-ios/` 是一份可直接 `inspect` / `report` 的合成 legacy-ios 样本。

## 5. 不移植的功能及原因

| 1.0 功能 | 1.0 的做法 | 为什么不移植 |
| --- | --- | --- |
| **地理词频**（`ExpertMode/geoAnalyse.py`）| jieba 分词后匹配全国省市区名，还依赖仓库外的 `geodata/data.sqlite` | 它只是「文本里出现了地名」，**不是定位数据**；容易被当成真实出行轨迹。依赖外部数据、可比性差。2.0 非目标。 |
| **未回复统计**（`usageAnalyse.Lonelydude`）| 「某天有发出但无接收」或「有接收但无发出」，输出当天原文 | 这不是「对方没回我」的逐条语义；一天里正常来回也会被算成「未回复」，并会输出聊天原文。口径无法自洽，误读成本高。 |
| **撤回率排行**（`ExpertMode/baseAnalyse.BaseAnalyse`）| 按 `Message` 中的「撤回消息」计数 / 总条数 | 依赖文本匹配，微信版本的撤回提示文案 / 系统消息类型会变；1.0 还把它混进 Des 语义。2.0 只把撤回当 `system` 消息计数，不做排行。 |
| **MySQL 专家模式**（`ExpertMode/toMySQL.py`）| 先 `DROP TABLE` 再建表、逐条 INSERT、全部查询复制一套分析 | 复制逻辑 / 无迁移 / 硬编码口令；用户目标（留档、复用、匿名）由 **WIF** 更轻地满足。 |
| **5 分钟粒度的时频分布** | `TimeAll` 的 7×24×12 numpy 数组 | 2.0 保留 7×24 的「星期 × 小时」热力图；5 分钟粒度对年度阅读价值低、成本高。若未来需要，可基于 `time.daily` / 原始导出另做分析。 |
| **29 个分散 HTML/TXT/PDF、pyecharts 0.5.11** | 每个分析函数算完直接 `.render()` / 写 TXT | 无阅读顺序、无结论、无移动端 / 打印 / 可访问性；依赖 2018 年的 API 与 PhantomJS。2.0 改成一份离线年度特刊。 |
| **把聊天原文导出为 TXT**（深夜消息、未回复等）| `TimeSlice`、`MostDay`、`Lonelydude` 直接写原文 | 分享即泄密；2.0 只做聚合与摘要，**报告不嵌入完整聊天正文**（词频、表情、Top 榜只保留统计与短语）。 |
| **special / custom 群 / 公众号名单** | 旧代码里 15 + 2 个账号 md5 白名单 | 是原作者个人熟人关系的硬编码；换账号即错、泄露隐私、不可解释。2.0 只按规则推导类型；没有手工覆盖入口。 |
| **matplotlib PDF 走势图** | `timeAnalyse.RowLine`（按 `id%20==1` 抽样）| 被 ECharts 月度趋势（不抽样）取代；PDF 用浏览器「打印 / PDF」。 |

## 6. 破坏性变化清单

1. **入口变化**：不再有 `autoRun.py` / 旧 `run.bat` 流程；入口是 `weanalyse`（或 `python -m weanalyse`）与 5 个子命令。根目录 `run.bat` 已重写为同一 CLI 的 Windows 薄包装（无参数看帮助；不认旧参数）。旧教程的「双击 run.bat → autoRun」全部失效。
2. **输出变化**：29 个文件 → 1 个 `report.html`（默认 `outputs/report.html`）；旧的 TXT / 图表文件名不再存在。旧 HTML 的图表不能导入 2.0。
3. **依赖变化**：不再依赖 numpy / pandas / matplotlib / lxml / pyecharts / pyecharts-snapshot / PyMySQL；运行期只有 `jieba`。要求 Python ≥ 3.11。
4. **口径变化**：深夜从 01:00–06:00 → **00:00–05:59**；统计窗口含端点；系统消息一律不计入时间 / 关系 / 内容；类型图从「仅好友」扩到「所有非系统会话」；`total_messages` 只算非系统消息。
5. **默认日期变化**：不再默认 2019；不传 `--from/--to` 就用数据集自身的最早 / 最晚日期。要 2019 请显式传。
6. **分类变化**：删掉 special / custom 名单、硬编码 chat id；`conversation_kind` 只按 `@chatroom` / `gh_` / 联系人表推导。没有「把这个群当公众号」的配置项。
7. **路径变化**：数据用 `SOURCE` 位置参数，不再默认读 `data/` 或 `../../data`；报告用 `--out`（默认 `outputs/report.html`）；WIF 导出要求 `--out DIR`。
8. **Windows 旧批处理不再能用**：1.0 的 `run.bat` 归档为 `run-2019.bat`（它绑定的路径、升级命令与旧入口失效）；新的根目录 `run.bat` 只做 `python -m weanalyse %*`。
9. **贡献者接口变化**：没有旧函数可 import；没有 `SimpleMode` / `ExpertMode` 包。新的公开 API 是 `weanalyse.models`、`weanalyse.sources`、`weanalyse.analytics`、`weanalyse.report`、`weanalyse.cli`（见 [architecture.md](./architecture.md)）。

## 7. 常见问题（迁移版）

**Q：旧 `config` / 我改过的 special 名单怎么办？**
2.0 不设 special / custom 名单。群 / 公众号 / 好友只由会话标识推导。若你确实需要自定义分类，目前没有配置开关（属于明确未做的能力，见 architecture.md §13）。

**Q：旧 `outputs/` 下的 HTML 还能打开吗？**
它们是你磁盘上的静态文件，能打开就还能打开；但 2.0 不会再生成它们、不迁移它们的样式 / 数据。请把它们当历史快照。

**Q：以前 `data/` 目录和 `run.bat` 的相对路径为什么不再适用？**
2.0 的路径一律显式传参（`SOURCE` / `--out`），没有硬编码的相对路径；不会自动读取 `data/` 或写 `../../output`。新的根目录 `run.bat` 只是 `python -m weanalyse %*` 的包装，同样不读 `data/`。

**Q：为什么 2.0 的数字和 1.0 对不上？**
因为 1.0 有已知缺陷：写死 2019（`autoRun.py:10-11`）、`end_time` 只到当天 00:00（`basicTool.py:69-73`）、`time.mktime` 本地时区、混合系统消息 / 撤回；2.0 统一了口径并加了 `--timezone`。对照报告「方法与隐私」的 10 条 notes。

**Q：我能只迁一部分吗？**
可以：旧数据直接 `report` 即可；不必先 `export`。想留档 / 二次分析再 `export` 成 WIF。

**Q：1.0 的旧 `MM.sqlite` 是加密的吗？**
2.0 的 `legacy-ios` 只读明文 SQLite；如果文件打不开（例如实际是加密库或 WAL 损坏），会得到可读错误。我们不做解密、不猜密钥。

## 8. 迁移验收（建议照做）

- [ ] `weanalyse doctor` 全部通过（或只有可接受警告）。
- [ ] `weanalyse inspect <旧数据>` 的 `format` 为 `legacy-ios`，消息数与日期范围符合预期，warnings 已读。
- [ ] `weanalyse report <旧数据>` 退出码 0，生成单个 HTML，浏览器离线打开无报错。
- [ ] 报告「方法与隐私」里的窗口、总消息、系统消息数、时区与你预期一致。
- [ ] 若要分享：`--anonymize` 后确认联系人 / 群名 / 发言人无原名，并人工检查词频与高光里有无正文 PII。
- [ ] 若要长期留档：`weanalyse export ... --out <WIF>` 成功，且 `weanalyse report <WIF>` 可重出报告。
