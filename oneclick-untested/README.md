# One-Click Linux Unlock & Root Wizard (`UNTESTED`)

> [!WARNING]
> **UNTESTED AUTOMATED WRAPPER:** While the underlying binaries (`../bin/armeabi-v7a/read_state`, `../bin/armeabi-v7a/unlock_once`), OTA/boot scripts (`../tools/*.py`), and manual Phases 1–8 procedure in [`../README.md`](../README.md) and [`../docs/ROOT-PROCEDURE.md`](../docs/ROOT-PROCEDURE.md) were executed and verified on live hardware, **this automated one-click GUI/CLI wrapper (`oneclick-untested/`) has NOT yet been run end-to-end on a live YOC unit.** Use at your own risk, or follow the verified manual step-by-step instructions in the repository root.

---

## Overview

A self-contained, resumable Linux desktop GUI (`tkinter`) and terminal CLI (`--cli`) wizard that wraps the repository's verified primitives into one guided workflow:

* **Zero external pip dependencies** — uses only the Python 3.10+ standard library.
* **No sibling repository clone required** — reuses `../bin/armeabi-v7a/{read_state,unlock_once}`, `../NATIVE_SHA256.json`, `../profile.json`, and `../tools/*.py` directly from this repository.
* **Resumable 8-stage state machine** — performs a read-only probe first (never invoking `su` passively, avoiding Magisk's 10-second auto-deny), skips already-completed steps, enforces strict SHA-256 and device-identity checks, never auto-retries TEE writes, never calls `adb reboot bootloader`, and writes JSON receipts into `../work/`.

---

## Supported Target (Exact Match Required)

* **Device:** Walmart onn. 4K Streaming Box (`YOC`, serial prefix `GUSA`)
* **Firmware:** Android 14 `URO4.260304.011.B1` / `15051976`
* **Fingerprint:** `onn/onn_4k_gtv/YOC:14/URO4.260304.011.B1/15051976:user/release-keys`
* **Bootloader:** `01.01.260306.163417`, active slot `_a`

---

## Linux Quick Start

```bash
git clone https://github.com/firejackson1/yoc-14-root-unlock.git
cd yoc-14-root-unlock/oneclick-untested

# Optional: run offline unit & integrity tests first
python3 -m unittest discover -s tests -v

# Install adb/fastboot/python3-tk, USB udev rules, and Desktop launcher
./install-linux.sh

# Launch graphical wizard (or add --cli for terminal mode)
./run.sh
```

### CLI Flags

```bash
./run.sh --verify-files              # Offline SHA-256 verification of repository binaries
./run.sh --check-only                # Read-only status probe of connected YOC
./run.sh --cli --target <IP:5555>    # Run interactive terminal wizard
```
