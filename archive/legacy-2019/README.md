# WeAnalyse 1.0（2019–2020）归档

这里保存的是 WeAnalyse 1.0 的原始实现，仅作为历史档案保留，**不再维护**。
新版本（WeAnalyse 2.0）位于仓库根目录的 `src/weanalyse/`，请从根目录的 [README](../../README.md) 开始。
当前发布树已将旧调试入口中的账号和会话标识脱敏；实现结构与问题说明保留用于历史核对。

## 为什么归档

1.0 是 “iTunes 备份 → iTools 提取 → 明文 `MM.sqlite` → pyecharts 0.5.11 静态 HTML” 的 2019 年方案；
它已不能代表当前（2025–2026）的微信数据获取现状，也存在大量可维护性问题：

- 数据获取路径过时（`SimpleMode/basicTool.py` 读取未加密 `MM.sqlite`）；
- `SimpleMode/` 与 `ExpertMode/` 两套复制实现（21 个同名函数；usageAnalyse/timeAnalyse/wordcloudAnalyse 文本相似度 62–81%）；
- 硬编码日期（20 处 `1970-01-02`、`start_time = "2019-01-01"`）、硬编码用户/系统账号（21 个唯一 `Chat_<md5>` id、49 处字面量）；
- 43 行 SQL 字符串拼接、N+1 全表扫描（每个图表重新枚举每个会话）；
- 依赖 `pyecharts==0.5.11`（2018 年）与 `pyecharts-snapshot`（PhantomJS），`run.bat` 每次无锁升级最新依赖；
- 没有测试、配置、错误处理与统一入口；输出为 29 个散落的 HTML/TXT/PDF。

详细审计与证据见 `docs/research.md`；功能到 2.0 的迁移对照见 `docs/migration.md`。

## 文件

- `SimpleMode/`：原 “小白模式” 入口（`autoRun.py` + 7 个模块）
- `ExpertMode/`：原 “专家模式” MySQL 流程（`toMySQL.py` 等）
- `run-2019.bat`：原一键安装/运行脚本（会升级依赖并运行 `SimpleMode/autoRun.py`）
- `README-2019.md`：原始 README 原文（图片外链已失效）

## 许可

WeAnalyse 1.0 的历史发布及既有副本仍采用 GNU General Public License v3.0；原项目作者：ContrapunctusXIV 等。当前工作树的整体许可见仓库根 [LICENSE](../../LICENSE)，本次许可变更不追溯改变已经发布的历史版本。
