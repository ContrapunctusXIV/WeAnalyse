# 本地聊天记录阅读器

## 架构：轻量 IM 前端 + Datasette 兼容层

WeAnalyse 将筛选后的统一 `Dataset` 原子写入 companion SQLite，再在本机回环地址启动 **Uvicorn**。一个轻量 ASGI wrapper 提供双栏聊天页面、静态资源和只读消息 API；**Datasette 0.65.7** 保留原有表格 JSON、过滤与行页面兼容。界面不依赖前端框架、CDN 或远程字体，也没有复制或修改 Datasette 源码。

默认 `/messages/messages` 展示 IM 界面：左侧搜索和切换会话，右侧按时间阅读消息气泡，支持加载更早、当前会话 / 全部会话正文搜索、日期分隔和移动端返回会话列表。`/reader-api/conversations` 与 `/reader-api/messages` 使用参数化 SQLite 查询、字段白名单和最多 200 条分页；`/messages/messages.json` 仍可使用原来的 Datasette 查询。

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

聊天页面可直接搜索会话或消息正文。正文搜索支持中文任意子串，可切换“当前会话 / 全部会话”；筛选状态写回 URL，报告中的联系人、热词、连续聊天和消息片段链接会自动带入对应条件。界面不会一次加载完整数据库。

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
- 聊天页面、消息 API 和 Datasette 兼容层都校验 HTTP Host，只接受当前回环地址与端口，避免被其他网站通过 DNS 重绑定读取。
- SQLite 归档使用原子替换，重复生成前释放旧连接；Datasette 使用 immutable 只读连接，自定义 API 使用 `mode=ro` 与 `PRAGMA query_only`。
- v2 归档的公开主库只保存随机 `media_ref`；原始媒体定位信息放在独立私有 sidecar，绝不挂载到 Datasette。媒体端点另校验随启动变化的令牌、文件类型、大小和 Range。
- 自定义 API 使用参数化查询；排序字段、消息类型、收发方向和分页大小均做白名单 / 范围校验，不接受任意 SQL。
- 关闭任意 SQL、原库下载和 CSV 流式导出；每页 50 行，单次最多 200 行。
- 回环绑定不限制同机其他用户或进程。不要把阅读器端口映射到公网，也不要在不可信共享账户环境中展示敏感聊天。
- 关闭工作台时停止 Uvicorn、关闭所有 SQLite 句柄，再清理临时导入目录。报告旁的 companion SQLite 不会随报告自动删除，因为它包含所选消息正文，需像原始导出一样保管或手动删除。
- 匿名化报告先替换名称再写 companion SQLite，但匿名化仍不覆盖正文里的手机号、地址等所有 PII。

## 功能边界

默认界面是只读聊天档案，不提供发送消息、已读状态或虚构的输入框。v2 媒体索引支持按需解密图片、将本地 SILK 语音转为 WAV，以及验证/转码后播放 MP4；懒加载失败时仍保留摘要。旧 v1 归档没有媒体定位信息，不能凭空恢复预览。表情的可用性取决于能否可靠定位并验证本地文件，WXGF 等未知格式不会冒充 GIF/MP4。

具体格式限制、缓存生命周期和开源组件许可证见 **[本地媒体浏览与开源组件](media.md)**。

## 开源选型记录（2026-12-23）

- [LC044/WeChatMsg](https://github.com/LC044/WeChatMsg)：当前主分支停止更新且只剩文档，无法作为可维护嵌入底座。
- [sjzar/chatlog](https://github.com/sjzar/chatlog)：作者已于 2025-10-20 移除代码、历史和预编译程序，不再提供支持或安全修复。
- [LifeArchiveProject/WeChatDataAnalysis](https://github.com/LifeArchiveProject/WeChatDataAnalysis)：功能接近且活跃，但当前仓库未提供 LICENSE，且其内部 API/数据格式不能直接接收 WeAnalyse Dataset，不能合法随意复制集成。
- [xuchengsheng/wx-dump-4j](https://github.com/xuchengsheng/wx-dump-4j)：MIT，但当前版本偏移仅覆盖微信 3.9.x，Java 技术栈也不匹配。
- [WeFlow](https://github.com/hicccc77/WeFlow)：本地 Electron 阅读器，但 CC BY-NC-SA 许可、分发体积和缺少稳定外部 API 不适合直接嵌入。

因此保留 Datasette 作为兼容薄侧车，并以少量原生 HTML / CSS / JavaScript 提供专注阅读的 IM 界面，而不是复制停维护项目、无许可项目或引入重型聊天框架。

## 大库使用建议

大型数据库的正文 contains 查询可能需要扫描较多记录，耗时取决于硬件、数据规模和其他过滤条件；companion SQLite 也可能大于原导出。应先按会话、类型或时间缩小范围，不把本机基准外推成所有环境下的性能承诺。真实数据的基准结果只保留在本机私有输出中，不进入公开文档或发布包。
