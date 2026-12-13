import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core.db import ScoutDatabase
from core.frontmatter import parse_markdown_document
from scripts.ops.setup_acceptance_env import build_acceptance_environment


class TestAcceptanceEnvironmentSetup(unittest.TestCase):
    def test_acceptance_has_a_readable_chart_in_both_summary_and_body(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = build_acceptance_environment(Path(tmp) / "demo")
            vault = Path(result["vault_root"])
            article = next((vault / "Clippings").glob("长程 Agent*.md"))
            doc = parse_markdown_document(article.read_text())
            summary = doc.fields["summary"]
            self.assertIn("**54% 升至 87%**", summary)
            self.assertIn("\n- ", summary)
            self.assertIn("### ", summary)
            embed = next(line for line in summary.splitlines() if line.startswith("![["))
            self.assertIn(embed, doc.body)
            self.assertIn("87%", (vault / embed[3:-2]).read_text())

    def test_build_isolated_acceptance_environment_is_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / ".runtime-test" / "acceptance"
            res = build_acceptance_environment(target, reset=True)
            vault = Path(res["vault_root"])
            db_path = Path(res["db_path"])
            self.assertTrue(vault.is_dir())
            self.assertTrue(db_path.is_file())
            self.assertEqual(res["legacy_indexed"], 4)
            self.assertEqual(len(res["today_clipped"]), 4)

            db = ScoutDatabase(db_path)
            with db.connect() as conn:
                total = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
                pending = conn.execute("SELECT COUNT(*) FROM articles WHERE status = 'pending_retry'").fetchone()[0]
                tiers = {
                    r["tier"]
                    for r in conn.execute("SELECT DISTINCT tier FROM recommendations WHERE is_current = 1").fetchall()
                }
            # 4 legacy + 4 today + 1 pending_retry = 9
            self.assertEqual(total, 9)
            self.assertEqual(pending, 1)
            self.assertTrue({"精读", "略读", "仅需了解", "待总结"}.issubset(tiers))

    def test_unmarked_nonempty_directory_survives_default_and_explicit_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "acceptance"
            target.mkdir()
            keep = target / "user-note.md"
            keep.write_text("preserve me", encoding="utf-8")

            for reset in (False, True):
                with self.subTest(reset=reset):
                    with self.assertRaisesRegex(ValueError, "unmarked"):
                        build_acceptance_environment(target, reset=reset)
                    self.assertEqual(keep.read_text(encoding="utf-8"), "preserve me")
                    self.assertEqual(list(target.iterdir()), [keep])

    def test_marked_fixture_reuses_existing_notes_and_preserves_reset_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "acceptance"
            first = build_acceptance_environment(target)
            self.assertFalse(first["reused"])
            user_note = Path(first["vault_root"]) / "Clippings" / "My session note.md"
            user_note.write_text("session annotation", encoding="utf-8")
            reused = build_acceptance_environment(target)
            self.assertTrue(reused["reused"])
            self.assertEqual(reused["today_clipped"], first["today_clipped"])
            self.assertEqual(user_note.read_text(encoding="utf-8"), "session annotation")
            refreshed = build_acceptance_environment(target, reset=True)
            backup = Path(refreshed["previous_fixture"])
            self.assertTrue(backup.is_relative_to(target.parent.resolve()))
            self.assertFalse(user_note.exists())
            self.assertEqual((backup / "vault/Clippings/My session note.md").read_text(), "session annotation")

    def test_launcher_uses_selected_python_and_reuses_an_owned_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "acceptance"
            result = build_acceptance_environment(target)
            note = Path(result["vault_root"]) / "Clippings" / "Keep acceptance feedback.md"
            note.write_text("keep", encoding="utf-8")
            stub = root / "swift"
            stub.write_text(
                '#!/bin/bash\nif [[ "$*" == *--show-bin-path* ]]; then printf "%s\\n" "$SCOUT_TEST_BIN"; fi\n',
                encoding="utf-8",
            )
            stub.chmod(0o755)
            app = root / "ScoutApp"
            app.write_text(
                '#!/bin/bash\nprintf "app-entry=%s\\napp-python=%s\\napp-config=%s\\napp-settings=%s\\n" "$0" "$SCOUT_PYTHON" "$SCOUT_CONFIG_PATH" "$SCOUT_VAULT_SETTINGS"\nprintf "%s\\n" "$@"\n',
                encoding="utf-8",
            )
            app.chmod(0o755)
            repo = Path(__file__).resolve().parents[1]
            run = subprocess.run(
                ["bash", str(repo / "scripts/ops/launch_acceptance_app.sh"), str(target)],
                env={**os.environ, "PATH": f"{root}:{os.environ['PATH']}", "SCOUT_PYTHON": sys.executable,
                     "SCOUT_TEST_BIN": str(root), "SCOUT_SWIFT_BUILD_DIR": str(root / "build")},
                text=True, capture_output=True, check=False, timeout=30,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn(f"app-python={sys.executable}", run.stdout)
            self.assertIn(f"app-config={target.resolve() / 'isolated.toml'}", run.stdout)
            self.assertIn(f"app-settings={target.resolve() / 'vault-settings.json'}", run.stdout)
            self.assertIn(f"--fallback-vault\n{target.resolve() / 'vault'}\n", run.stdout)
            contents = root.resolve() / "build" / "Scout.app" / "Contents"
            self.assertIn(f"app-entry={contents / 'MacOS' / 'ScoutApp'}", run.stdout)
            with (contents / "Info.plist").open("rb") as info_file:
                info = plistlib.load(info_file)
            self.assertEqual(info["CFBundlePackageType"], "APPL")
            self.assertEqual(info["CFBundleExecutable"], "ScoutApp")
            self.assertEqual(Path(info["ScoutRepoRoot"]).resolve(), repo.resolve())
            self.assertEqual(info["ScoutPythonExecutable"], sys.executable)
            icon = contents / "Resources" / info["CFBundleIconFile"]
            self.assertEqual(icon.read_bytes()[:4], b"icns")
            guide = contents / "Resources" / "agent-skills.md"
            self.assertEqual(guide.read_bytes(), (repo / "docs/ops/agent-skills.md").read_bytes())
            self.assertEqual(note.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
