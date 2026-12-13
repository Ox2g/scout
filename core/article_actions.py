"""Explicit desktop actions on a snapshot of the selected records."""

from core.db import ScoutDatabase


def apply_action(db: ScoutDatabase, action: str, targets: list[dict]) -> None:
    if not isinstance(targets, list) or not targets:
        raise ValueError("请选择文章")
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for target in targets:
            if not isinstance(target, dict) or not isinstance(target.get("id"), str):
                raise ValueError("无效的文章")
            row = conn.execute("SELECT * FROM articles WHERE id = ?", (target["id"],)).fetchone()
            if row is None or any(k not in target or target[k] != row[k]
                                  for k in ("relative_path", "status", "content_hash")):
                raise ValueError("文章已变化，请重新扫描")
            if action == "restore":
                choice = None
            elif action == "ignore" and row["status"] != "indexed":
                choice = "ignore"
            elif (action == "original" and row["status"] == "needs_metadata"
                  and not row["source_url"] and not row["conflict_details"]):
                choice = "original"
            else:
                raise ValueError("文章状态不适用")
            conn.execute("UPDATE articles SET attention_choice = ? WHERE id = ?", (choice, row["id"]))
