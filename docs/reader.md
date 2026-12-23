# 本地聊天记录阅读器

## 架构：复用 Datasette，而不是重造聊天应用

WeAnalyse 将筛选后的统一 `Dataset` 原子写入 companion SQLite，再在本机回环地址启动 **Datasette 0.65.7 + Uvicorn**。表格、过滤、分页、行页面和 JSON API 由 Datasette 提供；本项目只负责归档、生命周期和报告深链，没有复制或修改 Datasette 源码。

- 上游：[simonw/datasette](https://github.com/simonw/datasette)
- 许可证：[Apache-2.0](https://github.com/simonw/datasette/blob/main/LICENSE)
- 过滤参数：[column__contains / exact / gte / lte](https://docs.datasette.io/en/stable/json_api.html#column-filter-arguments)
- 服务参数：[immutable、host、port](https://docs.datasette.io/en/stable/cli-reference.html#datasette-serve)

开发环境安装：

```powershell
python -m pip install -e ".[reader]"
```

Windows 便携 Release 已包含这些依赖，无需另装。

## 入口

1. 导入后，在筛选页点击“查看 / 搜索导入消息”，查看未筛选的本次导入。
2. 生成报告后，点击“查看 / 搜索消息”，查看**该报告实际保留**的消息。
3. 报告中的联系人、群聊和热词链接会带上对应过滤条件；重名会话优先用不可读 `conversation_ref` 区分。

报告输出 `report.html` 时，同目录会有 `report.reader.sqlite`。HTML 不内嵌完整正文，只保存阅读器 URL、数据库文件名和必要的引用。链接指向当前工作台；服务停止、换机、换库、动态端口变化或转发报告后，链接可能失效，这是设计边界。

## 搜索与过滤

中文任意子串使用 `text__contains`，不要只使用普通 FTS：

```text
text__contains=今天
text__contains=元宝
sender__exact=林夏
kind__exact=text
timestamp__gte=1735689600
conversation_ref__exact=<24 位引用>
_sort_desc=timestamp
```

多个条件可组合，行 ID 对应 `/messages/messages/<id>`，表格 JSON 对应 `/messages/messages.json`。普通 SQLite FTS5 unicode61 对连续中文并不是任意子串索引，trigram 也不匹配少于 3 个 Unicode 字符的关键词，因此本项目默认采用 `LIKE '%关键词%'` 的 contains 方案。大库 contains 会扫表，性能以实际基准为准，不能把它宣传为无限规模全文索引。

## 安全与隐私

- 只绑定 `127.0.0.1` / `localhost`，不使用目录挂载。
- SQLite 以 immutable 只读方式打开，使用原子替换，重复生成前释放旧连接。
- 关闭任意 SQL、原库下载和 CSV 流式导出；每页 50 行，单次最多 200 行。
- 回环绑定不限制同机其他用户或进程。不要把阅读器端口映射到公网，也不要在不可信共享账户环境中展示敏感聊天。
- 关闭工作台时停止 Uvicorn、关闭所有 SQLite 句柄，再清理临时导入目录。报告旁的 companion SQLite 不会随报告自动删除，因为它包含所选消息正文，需像原始导出一样保管或手动删除。
- 匿名化报告先替换名称再写 companion SQLite，但匿名化仍不覆盖正文里的手机号、地址等所有 PII。

## 功能边界

Datasette 是通用表格/JSON 浏览器，不是微信气泡界面。消息类型可用于过滤，但图片、语音、视频目前按类型和文本摘要展示，不承诺媒体解码或播放。需要完整媒体体验时，应使用专门的微信读取工具另行打开原始数据。

## 开源选型记录（2026-12-23）

- [LC044/WeChatMsg](https://github.com/LC044/WeChatMsg)：当前主分支停止更新且只剩文档，无法作为可维护嵌入底座。
- [sjzar/chatlog](https://github.com/sjzar/chatlog)：作者已于 2025-10-20 移除代码、历史和预编译程序，不再提供支持或安全修复。
- [LifeArchiveProject/WeChatDataAnalysis](https://github.com/LifeArchiveProject/WeChatDataAnalysis)：功能接近且活跃，但当前仓库未提供 LICENSE，且其内部 API/数据格式不能直接接收 WeAnalyse Dataset，不能合法随意复制集成。
- [xuchengsheng/wx-dump-4j](https://github.com/xuchengsheng/wx-dump-4j)：MIT，但当前版本偏移仅覆盖微信 3.9.x，Java 技术栈也不匹配。
- [WeFlow](https://github.com/hicccc77/WeFlow)：本地 Electron 阅读器，但 CC BY-NC-SA 许可、分发体积和缺少稳定外部 API 不适合直接嵌入。

因此选择 Datasette 作为薄侧车，而不是复制停维护项目、无许可项目或重新开发大型微信 UI。
+
+## 真实大库基准（2026-12-23）
+
+在同一台 Windows 机器上对 **2,107,313 条消息**实测：companion SQLite 为 **1,190,264,832 bytes（约 1.19 GB）**，写库与建索引约 22.6 秒。以下每项查询连续执行 5 次，均返回正确结果：
+
+| 查询 | 耗时范围 / 最慢一次 |
+| --- | --- |
+| `text__contains=今天` + 时间倒序 | 约 2.5–3.1 秒 |
+| `text__contains=元宝` + 时间倒序 | 约 3.5–4.9 秒 |
+| `text__contains=http` + 时间倒序 | 约 2.2–2.4 秒 |
+| 指定机器人群 + `text__contains=元宝` | 约 0.9–1.0 秒 |
+| 单行页面 `/messages/messages/1` | 约 0.05 秒 |
+
+因此 contains 在当前百万级数据上可用，但属于秒级扫描，且数据库体积可能大于原导出。大库应先按会话、类型或时间缩小范围；不能把结果外推成所有硬件、所有数据规模下的性能承诺。完整聚合结果见 `outputs/reader-benchmark.json`。
