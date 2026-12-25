# 第三方组件与许可（WeAnalyse 2.0）

> 维护人：ui（report 工作线）。最近更新：2026-12-23。
> 目标：让“离线单文件报告”在运行时不依赖任何 CDN、外链字体或远程脚本，同时完整保留第三方许可信息。

## 运行时内嵌组件

| 组件 | 版本 | 许可 | 位置 | 来源 |
| --- | --- | --- | --- | --- |
| Apache ECharts | **6.1.0** | Apache-2.0 | `src/weanalyse/report/assets/echarts.min.js` | <https://cdn.jsdelivr.net/npm/echarts@6.1.0/dist/echarts.min.js> |
| 系统字体栈（不打包字体文件） | — | 系统自带 | `report.css` | 使用读者本机的 Noto Serif SC / Source Han Serif SC / Songti SC / SimSun 及 Noto Sans SC / Microsoft YaHei 等系统字体；**不发起字体请求** |

完整 ECharts Apache-2.0、NOTICE、ZRender、d3 与 tslib 声明保存在 `src/weanalyse/report/assets/THIRD_PARTY_NOTICES.txt`，并由报告渲染器嵌入**每一份独立 HTML**，不只在仓库或 Release 中保留链接。

## 本地工作台与阅读器依赖

| 组件 | 用途 | 许可与分发 |
| --- | --- | --- |
| Datasette 0.65.7 | 保留 companion SQLite 的兼容表格、行页面与 JSON API；默认 IM 界面由 WeAnalyse 提供 | [Apache-2.0](https://github.com/simonw/datasette/blob/main/LICENSE)；作为本机服务运行，不复制其源码到 WeAnalyse |
| Uvicorn | 承载阅读器 ASGI wrapper 与 Datasette 应用，绑定回环地址并管理生命周期 | 随 Release 收集上游许可；版本见 `build-info.json` 与 `THIRD_PARTY_NOTICES.txt` |
| wechatauto-replica 1.3.0.13 | 可选 Windows 微信 4.x 数据库直读；本地图片/语音/视频定位与解码 | [Apache-2.0](https://github.com/fanyuantaier/wechatauto-replica/blob/main/LICENSE)；仅调用限定 API，上游及传递依赖许可见 Release `licenses/` |
| FFmpeg / FFprobe | 视频编码验证与按需转码 | [官方许可说明](https://ffmpeg.org/legal.html)；独立进程调用，实际版本、构建配置和源码获取方式须随 Release 记录 |
| SILK decoder | 本地语音 SILK → WAV | 复用 wechatauto-replica 随附的解码器；备用研究路线为 [silk-v3-decoder](https://github.com/kn007/silk-v3-decoder)（MIT，SILK SDK 另有 BSD 式通知） |

媒体索引、安全边界、格式限制和开源选型详见 **[本地媒体浏览与开源组件](media.md)**。

### Apache ECharts 6.1.0

- 上游项目：<https://echarts.apache.org/>（Apache Software Foundation）。
- 下载方式：在 Windows PowerShell 中用 `Invoke-WebRequest` 从 jsDelivr 下载官方 npm 包的 `dist/echarts.min.js`（下载日期：2026-12-23），随后作为 vendor 文件原样提交；**没有修改文件内容**，包括开头保留的 Apache 许可头。
- 文件大小：**1,121,883 bytes**。
- SHA-256：`B66B25AEB4DF84E33199DC21694014D336D222CBD9DEB0E5A7C14BD6AA0D0FD0`。
- 许可：**Apache License 2.0**。ECharts 的 NOTICE 文本为：

  ```text
  Apache ECharts
  Copyright 2017-2026 The Apache Software Foundation

  This product includes software developed at
  The Apache Software Foundation (https://www.apache.org/).
  ```

  许可全文见 <https://www.apache.org/licenses/LICENSE-2.0>；原文件头部也完整保留了 Apache 许可声明
  （`Licensed to the Apache Software Foundation (ASF) under one or more contributor license agreements...`）。
- 使用方式：`weanalyse.report.render_report()` 生成报告时把 `echarts.min.js` **整体内联**到
  `<script>` 标签中，因此报告在 `file://` 下离线可用，不加载 CDN，不发起网络请求。
  页面的方法/隐私章节与代码注释中均保留 “Apache ECharts 6.1.0（Apache-2.0）” 署名。
- 没有启用在线地图（ECharts 的地图资源会按需请求，本报告未使用 map 系列），也没有引入 ECharts 的扩展包、主题包或字体包。

### 校验命令（PowerShell）

```powershell
$f = 'src/weanalyse/report/assets/echarts.min.js'
(Get-Item $f).Length                       # 1121883
(Get-FileHash $f -Algorithm SHA256).Hash   # B66B25AEB4DF84E33199DC21694014D336D222CBD9DEB0E5A7C14BD6AA0D0FD0
Get-Content $f -TotalCount 22 -Encoding UTF8   # Apache 许可头
```

重新获取同一版本：

```powershell
Invoke-WebRequest -Uri 'https://cdn.jsdelivr.net/npm/echarts@6.1.0/dist/echarts.min.js' `
  -OutFile 'src/weanalyse/report/assets/echarts.min.js' -UseBasicParsing
```

## 不作为运行时依赖的组件

| 组件 | 用途 | 说明 |
| --- | --- | --- |
| Playwright（Python） | 开发/验收：自动打开系统 Chrome 截图、收集 console / 请求 | 仅开发与测试使用，不打包进报告；`tests/fixtures/verify_report.py` 与可选浏览器测试使用。Chrome 使用本机 `C:\Program Files\Google\Chrome\Application\chrome.exe`。 |
| jieba | 分析阶段中文分词（`weanalyse.text`） | 运行期 Python 依赖之一，但报告渲染器 `weanalyse.report` 只用标准库，导入 / 渲染不依赖 jieba。词频结果以纯 JSON 进入报告。 |
| pytest | 单元测试 | 开发依赖（见 `pyproject.toml` 的 `dev` extra）。 |

## 自制资源 / 无额外许可

- `src/weanalyse/report/template.html`、`report.css`、`report.js`：本项目原创（MITNC-1.0，与当前仓库整体许可一致）；第三方组件和已经发布的历史版本仍分别保留其原有许可。
- 报告内的日历热力图、词云、年轮图（SVG）均为本项目自写 DOM/SVG，没有引入第三方图表库或图标库。
- 纸张纹理是内联的 `data:image/svg+xml`（自写 `feTurbulence` 小 SVG），不产生网络请求。
- 报告不加载任何外部字体、图片、样式表或脚本；`examples/screenshots/` 的 PNG 为本地截图产物，仅用于验收与文档。

## 研究参考不再分发

WeChatDataAnalysis 等上游项目仅作为格式研究和兼容性参考。`wda-json` 是本项目独立实现的适配器；上游没有明确再分发许可的源码、README 快照不纳入本仓库或 Release，研究记录只保留结论与上游链接。
