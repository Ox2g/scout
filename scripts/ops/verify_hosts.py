#!/usr/bin/env python3
"""Report host installation evidence and run Scout's isolated CLI smoke test."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.host_adapters import verify_all_hosts


def main() -> int:
    parser = argparse.ArgumentParser(description="Check host installations and run Scout CLI with offline HTML")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="scout-host-verify-") as tmp:
        report = verify_all_hosts(repo_root=REPO_ROOT, work_dir=Path(tmp))

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for host in report["hosts"]:
            cap = host["capability"]
            print(
                f"[{host['display_name']}] app={cap['app_path'] or 'not_found'} "
                f"host_cli={cap['cli_path'] or 'not_found'} scout_cli={host['cli_write_ok']}"
            )
            print(f"  skill_discovery={cap['skill_discovery']} browser_access={cap['browser_access']}")
            for src, detail in host["sources"].items():
                msg = detail["blocked_reason"] or f"live_source={detail['live_source']}"
                print(f"  - {src}: {detail['status']} ({msg})")
            if host["recovery_steps"]:
                print("  recovery:")
                for step in host["recovery_steps"]:
                    print(f"    * {step}")

    all_cli_ok = all(h["cli_write_ok"] for h in report["hosts"])
    return 0 if all_cli_ok else 1


if __name__ == "__main__":
    sys.exit(main())
