import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.config import load_config


class TestVaultSettings(unittest.TestCase):
    def test_default_cli_uses_the_saved_clippings_and_index_together(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=True):
            repo = Path(temporary).resolve()
            clippings = repo / "My Vault" / "Clippings"
            clippings.mkdir(parents=True)
            runtime = repo / "runtime"
            runtime.mkdir()
            database = runtime / "vaults" / "selected.sqlite3"
            (runtime / "vault-settings.json").write_text(json.dumps({
                "clippings_path": str(clippings),
                "db_path": str(database),
            }))
            (repo / "config.toml").write_text("[scout]\nclippings_subdir = 'Archive'\n")

            config = load_config(repo_root=repo)

            self.assertEqual(config.clippings_dir, clippings)
            self.assertEqual(config.db_path, database)

            another_vault = repo / "Another Vault"
            override = load_config(vault_root=another_vault, repo_root=repo)
            self.assertEqual(override.clippings_dir, another_vault / "Archive")
            self.assertEqual(override.db_path, runtime / "scout.sqlite3")

    def test_explicit_config_and_explicit_subfolder_are_respected(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=True):
            repo = Path(temporary).resolve()
            fixture = repo / "isolated.toml"
            fixture.write_text("[scout]\nclippings_subdir = 'Archive'\n")
            selection = repo / "isolated" / "vault-settings.json"
            selection.parent.mkdir()
            database = selection.parent / "selected.sqlite3"
            selection.write_text(json.dumps({
                "clippings_path": str(repo / "Selected" / "Clippings"),
                "db_path": str(database),
            }))
            with patch.dict(os.environ, {"SCOUT_VAULT_SETTINGS": str(selection)}):
                self.assertEqual(load_config(repo_root=repo).db_path, database)
                config = load_config(fixture, repo_root=repo, clippings_subdir="Clippings")
                self.assertEqual(config.clippings_subdir, "Clippings")
                self.assertEqual(config.db_path, repo / "runtime" / "scout.sqlite3")
