# examples

- `demo-ios/` — `weanalyse demo` 生成的**纯合成** legacy-ios 结构数据（2025 全年，26,180 条，seed=2025；无真实聊天内容）。
  可直接用 `weanalyse report examples/demo-ios` 重新出报告。
- `demo-report.html` — 上述合成数据的最终离线报告（单文件，直接用浏览器打开）。
- `screenshots/` — 验收截图：
  - `final/` — QA 对最终 demo 的浏览器验收（1440×900 / 390×844 等）；
  - `real/` — demo 合成 payload 的早期截图；
  - `edge/` — 空数据、单日、跨年等压力/边界截图；
  - `*.png` 根目录 — 手工 sample payload 的设计稿（来自 `tests/fixtures/sample_payload.json`）。

> 真实微信数据产生的报告与截图**不入库**：它们写在 `outputs/`（已在 .gitignore 中）。
