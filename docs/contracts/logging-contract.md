# Scout 日志契约

**状态** `current` · 2026-12-11

本文档是 Scout 本地核心引擎与 CLI 日志行为的 Single Source of Truth，遵循项目 `ai-stack-logging` 规约。

## 路径与轮转

- 日志根目录：默认 `<runtime_dir>/logs/app/`（可通过环境变量 `SCOUT_LOG_DIR` 或调用参数覆盖）。
- 文件命名：`app-YYYY-MM-DD.log`（JSON Lines，每行一条完整 JSON 对象）。
- 轮转时区：默认 `UTC`；可通过 `SCOUT_LOG_TIMEZONE` 显式配置（如 `Asia/Shanghai`），仅影响自然日分区，不改变事件内 `timestamp` 的 UTC 语义。
- 保留天数：默认 `retentionDays = 7`（当前日为第 1 天，保留当前日及前 6 个自然日），可通过 `SCOUT_LOG_RETENTION_DAYS` 配置（必须为正整数）。
- 清理时机：logger 初始化时清理一次，运行期间按目标时区自然日最多清理一次。只删除文件名严格匹配 `app-YYYY-MM-DD.log` 且日期早于保留窗口的文件；未知文件、子目录与日志根目录不得删除。

## 时间语义

- 日志 `timestamp` 与系统元数据时间（`created_at_utc`、`updated_at_utc`、`effective_at_utc`、`valid_until_utc`）统一使用带时区的 UTC ISO 8601 格式（`YYYY-MM-DDTHH:MM:SS.ffffff+00:00`）。
- 外部文章来源的业务时间（如 Markdown YAML 中的 `published` 与本地剪藏日历日 `created`）沿用来源语义，存储时不做隐式本地时区改写。

## 字段与 Trace 传播

- 每条日志必须包含：`timestamp`、`level`、`traceId`、`module`、`operation`、`status`、`message`。
- 入口继承上游传入或环境变量 `SCOUT_TRACE_ID` 中的受信任 `traceId`；缺失时生成不可预测的 UUIDv4。
- 关键操作成对记录 `start` 与终态（`success`、`error`、`timeout`、`skipped`）。
- 终态必须包含非负整数 `durationMs`；`error` 终态必须包含稳定 `errorCode`。
- 动态资源 ID（如 `articleId`、`tagId`、`policyVersion`）写入 `fields` 字典，不拼入 `operation`。

## 脱敏与写失败降级

- 序列化前递归脱敏所有包含以下敏感键名模式的字段（不区分大小写）及字符串内的凭据模式：`api_key`、`apikey`、`token`、`authorization`、`bearer`、`cookie`、`password`、`passwd`、`password_hash`、`secret`、`session_secret`、`encryption_key`、`dsn`、`credential`。
- 正文内容不写入普通日志，仅记录 ID、路径、字节数、hash 或摘要统计。
- 引号内的凭据值同样脱敏，包括带空格或转义引号的字符串。
- 日志序列化或写入失败时跳过该条记录，保留原 trace ID 和业务返回值。stderr 只报告故障阶段与异常类型。初始化目录不可写时使用相同降级方式。

## 测试入口

- 单元测试：`tests/test_logging.py`（验证 UTC 默认、显式时区覆盖、7 天保留边界、未知文件保护、trace 传播、start/终态耗时与错误码、递归脱敏、并发 JSONL 完整性与写失败降级）。
