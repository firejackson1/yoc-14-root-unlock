#!/usr/bin/env python3
"""onn. 4K Streaming Box (YOC) — One-Click Linux Unlock & Root Wizard.

Launches the Tkinter desktop GUI automatically when a graphical display is
available, or falls back cleanly to the interactive terminal wizard (--cli).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from yoc_core.unlock_engine import verify_packaged_files


def _can_launch_gui() -> bool:
    if sys.platform == "linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="One-click unlock & root wizard for the onn. 4K Streaming Box (YOC, Android 14 / 15051976)."
    )
    parser.add_argument("--cli", action="store_true", help="Force interactive terminal mode instead of GUI")
    parser.add_argument("--target", help="Explicit ADB device serial or IP:5555")
    parser.add_argument("--adb", help="Explicit path to adb binary")
    parser.add_argument("--fastboot", help="Explicit path to fastboot binary")
    parser.add_argument("--check-only", action="store_true", help="Read-only device probe (CLI mode)")
    parser.add_argument("--verify-files", action="store_true", help="Verify packaged binary hashes offline and exit")
    args = parser.parse_args(argv)

    if hasattr(os, "umask"):
        os.umask(0o077)

    if args.verify_files:
        verified = verify_packaged_files()
        print(json.dumps({"packaged_inputs_verified": True, "files": verified}, indent=2))
        return 0

    if args.cli or args.check_only or not _can_launch_gui():
        from yoc_ui.cli import run_cli
        return run_cli(
            target=args.target,
            adb=args.adb,
            fastboot=args.fastboot,
            check_only=args.check_only,
        )

    from yoc_ui.gui import run_gui
    return run_gui(target=args.target, adb=args.adb, fastboot=args.fastboot)


if __name__ == "__main__":
    sys.exit(main())
