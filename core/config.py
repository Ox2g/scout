"""Local runtime configuration loader for Scout."""

from __future__ import annotations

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
    repo_root: Path | None = None,
) -> ScoutConfig:
    root = repo_root or Path(__file__).resolve().parent.parent
    data: dict[str, object] = {}

    candidate_cfg = Path(config_path) if config_path else (root / "config.toml")
    if candidate_cfg.exists():
        with open(candidate_cfg, "rb") as fh:
            data = tomllib.load(fh)

    scout_section = data.get("scout", {}) if isinstance(data.get("scout"), dict) else {}

    resolved_vault = (
        Path(vault_root)
        if vault_root is not None
        else Path(
            os.environ.get("SCOUT_VAULT_ROOT")
            or scout_section.get("vault_root")
            or (root / ".runtime-test" / "vault")
        )
    )
    resolved_db = (
        Path(db_path)
        if db_path is not None
        else Path(
            os.environ.get("SCOUT_DB_PATH")
            or scout_section.get("db_path")
            or (root / "runtime" / "scout.sqlite3")
        )
    )
    resolved_logs = (
        Path(log_dir)
        if log_dir is not None
        else Path(
            os.environ.get("SCOUT_LOG_DIR")
            or scout_section.get("log_dir")
            or (resolved_db.parent / "logs" / "app")
        )
    )
    clippings_subdir = str(scout_section.get("clippings_subdir") or "Clippings")
    return ScoutConfig(
        vault_root=resolved_vault.expanduser().resolve(),
        db_path=resolved_db.expanduser().resolve(),
        log_dir=resolved_logs.expanduser().resolve(),
        clippings_subdir=clippings_subdir,
    )
