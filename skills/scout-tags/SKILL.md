---
name: scout-tags
description: 通过对话创建、合并、拆分和迭代 Scout 主题分类，预览影响范围，按历史文章安全重分类，并支持中断恢复、手工标签保护与回滚。
---

# Scout Tags Skill

当用户希望新建分类、合并同义分类、拆分过宽分类、回顾历史文章重打标签，或撤销某次自动重分类时，使用本 skill。

## 原则

1. **先预览影响范围再执行**：对新建、合并、拆分和历史重分类，先给出规则变化、与相近标签的边界、受影响篇数和代表性文章。
2. **保护手工标签与未知属性**：写回 Markdown 前重新读取文件并导入新增手工标签；只变更 Scout 管理的自动标签，绝不覆盖 `manual_markdown`/`user_chat` 标签、`memo` 或未知 YAML 字段。
3. **可恢复与可回滚**：批量历史重分类按 `(taxonomy_version, article_id)` 持久化进度，中断后重跑幂等续跑；回滚仅撤销该版本自动变更。

## CLI 入口

- 新增分类并预览/重分类：
  ```bash
  python3 -m core.cli --vault "<VAULT>" --db "<DB>" tag-create "智能体评测" --definition "..." --aliases "Agent Eval,评测基准"
  python3 -m core.cli --vault "<VAULT>" --db "<DB>" tag-reclassify --version <V> --tag "智能体评测" --preview
  python3 -m core.cli --vault "<VAULT>" --db "<DB>" tag-reclassify --version <V> --tag "智能体评测"
  ```
- 合并分类（保留旧称为别名并去重）：
  ```bash
  python3 -m core.cli --vault "<VAULT>" --db "<DB>" tag-merge "Agent 开发" "AI 智能体"
  ```
- 回滚某次自动重分类版本：
  ```bash
  python3 -m core.cli --vault "<VAULT>" --db "<DB>" tag-rollback <V>
  ```
