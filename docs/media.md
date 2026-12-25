# 本地媒体浏览与开源组件

## 支持边界

WeAnalyse 的阅读器按需读取本机已有媒体，不上传文件，也不通过 UI 自动操作微信或从 CDN 补下载。旧 v1 工作区/报告仍可阅读，但没有媒体定位引用；只有重新导入或补建索引后生成的 v2 归档才能提供媒体预览。

| 类型 | 当前实现 | 无法提供时的常见原因 |
| --- | --- | --- |
| 图片 | 通过 `wechatauto-replica` 按 `local_id + shard` 定位并解密，按原图、中档、缩略图顺序尝试；仅返回验证过的 JPEG/PNG/GIF/WebP | 本地未落地、密钥不可用、格式无法安全转换、超过大小限制 |
| 语音 | 从本地 `VoiceInfo` 取已保存 SILK，复用上游 SILK 解码器转为 WAV；只有成功得到 WAV 才提供播放 | 未播放/未下载、原始数据已清理、SILK 损坏或解码超时 |
| 视频 | 定位本地 MP4，使用 FFprobe 验证；H.264/AAC 直接流式播放，其他编码按需用 FFmpeg 转为 H.264/AAC | 文件缺失、编码/封装异常、转码超时或超过大小限制 |
| 表情 | 对普通聊天附件中可按 MD5 精确定位的文件复用图片解密器，仅返回验证过的图片；本次 38 条真实样本均未找到本地图片，仍显示摘要 | 独立表情库的存储方式尚未完整适配；WXGF 等格式不能冒充普通 GIF/MP4，CDN 地址不当作本地文件 |

图片/表情限制 20 MiB，语音解码后限制 50 MiB，视频限制 256 MiB。媒体只在进入消息视口后加载，音视频不自动播放。

## 私有索引与安全

- Reader v2 主库只保存 32 位随机 `media_ref`；原始账号、会话 ID、`local_id/server_id/shard` 和路径只写入独立私有 sidecar，sidecar 不挂载到 Datasette。
- 主库和 sidecar 使用同一随机 `archive_id` 配对。sidecar 先落盘，主库最后原子替换；缺失、损坏或错配时仅媒体降级，正文仍可读。
- 媒体 URL 必须同源，并携带每次 Reader 启动随机生成的令牌。服务仅绑定回环地址并沿用 Host allowlist。
- provider 校验账号根目录、精确分片、消息类型和缓存路径；拒绝路径穿越、符号链接/reparse 逃逸、MIME 欺骗、空文件和超限文件。
- 图片与语音按内容魔数识别；视频支持 GET/HEAD 和单段 Range，采用文件流式响应，不一次性读入内存。
- 解密/转码在受控临时缓存中按引用哈希隔离，最多两个并发工作；关闭阅读器时清理。原始微信文件始终只读。

## 开源选型与许可证

| 组件 | 用途 | 选择与许可 |
| --- | --- | --- |
| [wechatauto-replica](https://github.com/fanyuantaier/wechatauto-replica) | 微信 4.x 图片定位/解密、语音和视频定位、SILK 调用 | [Apache-2.0](https://github.com/fanyuantaier/wechatauto-replica/blob/main/LICENSE)。仅调用限定媒体 API，不复制或重新许可上游实现；上游声明 AI 生成及 Python 3.12 验证边界需由本机 Python 3.13 样本测试补充验证。 |
| [FFmpeg](https://ffmpeg.org/) / FFprobe | 视频编码验证和按需转码，亦可处理 GIF/WXGF 的已验证转换路径 | [官方许可说明](https://ffmpeg.org/legal.html)。使用独立进程；发行时应固定无 `--enable-nonfree` 的构建、保存配置/源码获取方式及第三方通知。 |
| [silk-v3-decoder](https://github.com/kn007/silk-v3-decoder) | SILK 开源解码路线参考及备用实现 | [MIT](https://github.com/kn007/silk-v3-decoder/blob/master/LICENSE)，内置 SILK SDK 另有 BSD 式通知和专利声明。优先复用现有上游已附带的解码器；不捆绑来源不明的旧 exe。 |
| [WeFlow](https://github.com/hicccc77/WeFlow) | 仅作行为和格式研究 | [CC BY-NC-SA 4.0](https://github.com/hicccc77/WeFlow/blob/main/LICENSE) 的非商业与相同方式共享要求不能因本项目改用 MITNC 而忽略；不复制或改写其代码。 |
| [PyWxDump](https://github.com/xaoyaoo/PyWxDump)、[WeChatMsg / MemoTrace](https://github.com/LC044/WeChatMsg) | 未采用 | 当前官方仓库已无可审查的实现代码；不从来源不明的镜像或 fork 引入。 |

本页是架构与选型说明，不替代各组件完整许可证。Release 仍需保留实际使用版本的许可证、NOTICE、构建配置和源码获取信息。
