"""Offline unit tests for oneclick-untested core logic, integrity checks, and safety guards."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

APP_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_ROOT))

from yoc_core.config import (  # noqa: E402
    EXPECTED_PARTITIONS_PATH,
    MAGISK_APK_SHA256,
    PATCHED_BOOT_SHA256,
    STOCK_BOOT_SHA256,
    STOCK_BOOT_SIZE,
    load_profile,
)
from yoc_core.root_engine import extract_magisk_kit, validate_image_file  # noqa: E402
from yoc_core.transport import StopError, parse_getprop  # noqa: E402
from yoc_core.unlock_engine import (  # noqa: E402
    parse_lock_state,
    validate_yoc_identity,
    verify_packaged_files,
)


def _valid_props(**overrides: str) -> dict[str, str]:
    base = {
        "ro.product.device": "YOC",
        "ro.serialno": "GUSA1234567890",
        "ro.build.fingerprint": "onn/onn_4k_gtv/YOC:14/URO4.260304.011.B1/15051976:user/release-keys",
        "ro.bootloader": "01.01.260306.163417",
        "ro.boot.slot_suffix": "_a",
        "ro.product.cpu.abilist": "armeabi-v7a,armeabi",
        "ro.boot.flash.locked": "1",
        "ro.boot.vbmeta.device_state": "locked",
        "ro.boot.verifiedbootstate": "green",
        "sys.boot_completed": "1",
    }
    base.update(overrides)
    return base


class TestYocOneClick(unittest.TestCase):
    def test_packaged_native_files_match_sha256_manifest(self) -> None:
        verified = verify_packaged_files()
        self.assertEqual(len(verified), 6)
        self.assertIn("bin/armeabi-v7a/read_state", verified)
        self.assertIn("bin/armeabi-v7a/unlock_once", verified)

    def test_expected_partitions_table_matches_config(self) -> None:
        expected = json.loads(EXPECTED_PARTITIONS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(expected["boot"]["size"], STOCK_BOOT_SIZE)
        self.assertEqual(expected["boot"]["sha256"], STOCK_BOOT_SHA256)

    def test_parse_getprop(self) -> None:
        raw = "[ro.product.device]: [YOC]\n[ro.boot.slot_suffix]: [_a]\nmalformed line\n"
        parsed = parse_getprop(raw)
        self.assertEqual(parsed, {"ro.product.device": "YOC", "ro.boot.slot_suffix": "_a"})

    def test_identity_validation_accepts_exact_yoc(self) -> None:
        prof = load_profile()
        binding = validate_yoc_identity(_valid_props(), profile=prof, require_unlocked=False)
        self.assertEqual(binding["ro.product.device"], "YOC")

    def test_identity_validation_rejects_wrong_device_or_slot_or_serial(self) -> None:
        prof = load_profile()
        for bad in (
            {"ro.product.device": "jarvis2"},
            {"ro.serialno": "JUSA1234567890"},
            {"ro.boot.slot_suffix": "_b"},
            {"ro.bootloader": "01.01.240321.093522"},
            {"ro.gsid.image_running": "1"},
        ):
            with self.assertRaises(StopError):
                validate_yoc_identity(_valid_props(**bad), profile=prof)

    def test_identity_validation_requires_orange_when_unlocked(self) -> None:
        prof = load_profile()
        with self.assertRaises(StopError):
            validate_yoc_identity(_valid_props(), profile=prof, require_unlocked=True)
        binding = validate_yoc_identity(
            _valid_props(
                **{
                    "ro.boot.flash.locked": "0",
                    "ro.boot.vbmeta.device_state": "unlocked",
                    "ro.boot.verifiedbootstate": "orange",
                }
            ),
            profile=prof,
            require_unlocked=True,
        )
        self.assertEqual(binding["ro.boot.verifiedbootstate"], "orange")

    def test_parse_lock_state_strict(self) -> None:
        sample = (
            '{"stage":"open","rc":0,"errno":0,"ret":"0x00000000","origin":4}\n'
            '{"stage":"lock_state","rc":0,"errno":0,"ret":"0x00000000","origin":4,"a":1,"b":0,"c":0}\n'
            '{"stage":"finished","uid":2000,"euid":2000,"write_commands":0}\n'
        )
        self.assertEqual(parse_lock_state(sample), 1)
        self.assertEqual(parse_lock_state(sample.replace('"a":1', '"a":0')), 0)
        with self.assertRaises(StopError):
            parse_lock_state(sample.replace('"a":1', '"a":2'))
        with self.assertRaises(StopError):
            parse_lock_state("not json")

    def test_validate_image_file_checks_size_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "img.bin"
            data = b"hello world"
            p.write_bytes(data)
            h = hashlib.sha256(data).hexdigest()
            validate_image_file(p, len(data), h, "test")
            with self.assertRaises(StopError):
                validate_image_file(p, len(data) + 1, h, "test")
            with self.assertRaises(StopError):
                validate_image_file(p, len(data), "0" * 64, "test")

    def test_extract_magisk_kit_layout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            apk = Path(td) / "Magisk.apk"
            kit = Path(td) / "kit"
            with zipfile.ZipFile(apk, "w") as zf:
                for lib in ("busybox", "magisk", "magiskinit", "magiskboot", "init-ld", "magiskpolicy"):
                    zf.writestr(f"lib/armeabi-v7a/lib{lib}.so", f"bin-{lib}".encode())
                zf.writestr("lib/arm64-v8a/libmagisk.so", b"arm64-should-be-ignored")
                zf.writestr("assets/boot_patch.sh", b"#!/system/bin/sh\n")
                zf.writestr("assets/util_functions.sh", b"# funcs\n")
                zf.writestr("assets/addon.d.sh", b"# addon\n")
                zf.writestr("assets/stub.apk", b"PKstub")
            with mock.patch("yoc_core.root_engine.sha256_file", return_value=MAGISK_APK_SHA256):
                extracted = extract_magisk_kit(apk, kit)
            self.assertIn("busybox", extracted)
            self.assertIn("magiskboot", extracted)
            self.assertIn("boot_patch.sh", extracted)
            self.assertIn("stub.apk", extracted)
            self.assertEqual((kit / "magisk").read_bytes(), b"bin-magisk")

    def test_linux_scripts_use_lf_line_endings(self) -> None:
        for rel in ("run.sh", "install-linux.sh", "YOC-Root-Unlock.desktop", "yoc_oneclick.py"):
            raw = (APP_ROOT / rel).read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{rel} must use LF line endings for Linux!")

    def test_patched_boot_hash_constant(self) -> None:
        self.assertEqual(
            PATCHED_BOOT_SHA256,
            "639060ccec7f7419f665a66faf630059606ffb428199a765a64afba8f0fd0cd8",
        )


if __name__ == "__main__":
    unittest.main()
