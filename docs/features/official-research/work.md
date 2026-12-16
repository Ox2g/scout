# 官方研究补录

状态：planned

| ID | 依赖 | 验收与验证 |
| --- | --- | --- |
| R1 | 无 | 从 OpenAI 双入口、Anthropic 总表与七分类、Google DeepMind 与 Gemini、DeepSeek 研究和动态枚举公开链接。离线样例验证翻页、异常与重复，在线只读对照数量 |
| R2 | R1 | 按 Scout URL 查缺，保留多来源，失败显式报告。隔离库验证写入、重跑跳过和断点续跑 |
| R3 | R2 | Agent 通过 scout-clip 逐篇阅读、总结和写入。验证技能入口、交接说明与 Python 回归，不写真实库 |
