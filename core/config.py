"""Local runtime configuration loader for Scout."""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ScoutConfig:
    vault_root: Path
    db_path: Path
    log_dir: Path
    clippings_subdir: str = "Clippings"

    @property
    def clippings_dir(self) -> Path:
        return self.vault_root / self.clippings_subdir


def load_config(
    config_path: Path | str | None = None,
    *,
    vault_root: Path | str | None = None,
    db_path: Path | str | None = None,
    log_dir: Path | str | None = None,
    clippings_subdir: str | None = None,
    repo_root: Path | None = None,
) -> ScoutConfig:
    root = repo_root or Path(__file__).resolve().parent.parent
    data: dict[str, object] = {}

    candidate_cfg = Path(config_path) if config_path else (root / "config.toml")
    if candidate_cfg.exists():
        with open(candidate_cfg, "rb") as fh:
            data = tomllib.load(fh)

    scout_section = data.get("scout", {}) if isinstance(data.get("scout"), dict) else {}
    configured_vault = vault_root if vault_root is not None else os.environ.get("SCOUT_VAULT_ROOT")
    selected_dir = selected_db = None
    if not config_path and (not configured_vault or db_path is None):
        selection_path = Path(os.environ.get("SCOUT_VAULT_SETTINGS") or root / "runtime" / "vault-settings.json")
        if selection_path.is_file():
            with selection_path.open(encoding="utf-8") as fh:
                selection = json.load(fh)
            selected_dir = Path(selection["clippings_path"])
            selected_db = Path(selection["db_path"])
            if not selected_dir.is_absolute() or selected_dir.name != "Clippings" or not selected_db.is_absolute():
                raise ValueError(f"Invalid Scout Vault settings: {selection_path}")
            if ((configured_vault and Path(configured_vault).expanduser().resolve() != selected_dir.parent)
                    or clippings_subdir not in (None, "Clippings")):
                selected_dir = selected_db = None

    resolved_vault = (
        Path(vault_root)
        if vault_root is not None
        else Path(
            configured_vault
            or (selected_dir.parent if selected_dir else None)
            or scout_section.get("vault_root")
            or (root / ".runtime-test" / "vault")
        )
    )
    resolved_db = (
        Path(db_path)
        if db_path is not None
        else Path(
            os.environ.get("SCOUT_DB_PATH")
            or selected_db
            or scout_section.get("db_path")
            or (root / "runtime" / "scout.sqlite3")
        )
    )
    resolved_logs = (
        Path(log_dir)
        if log_dir is not None
        else Path(
            os.environ.get("SCOUT_LOG_DIR")
            or (scout_section.get("log_dir") if selected_dir is None else None)
            or (resolved_db.parent / "logs" / "app")
        )
    )
    resolved_subdir = clippings_subdir or (
        selected_dir.name if selected_dir else str(scout_section.get("clippings_subdir") or "Clippings")
    )
    return ScoutConfig(
        vault_root=resolved_vault.expanduser().resolve(),
        db_path=resolved_db.expanduser().resolve(),
        log_dir=resolved_logs.expanduser().resolve(),
        clippings_subdir=resolved_subdir,
    )
