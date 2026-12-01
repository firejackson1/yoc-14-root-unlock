"""Pinned hardware profile, firmware URLs, SHA-256 digests, and path layout.

STATUS: UNTESTED WRAPPER — reuses the verified root-level binaries, profile.json,
NATIVE_SHA256.json, and tools/*.py directly from the parent repository.
"""
from __future__ import annotations

import json
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = APP_ROOT.parent

# Reuse canonical repository files directly (zero binary duplication)
ASSETS_DIR = REPO_ROOT
WORK_DIR = REPO_ROOT / "work"
CACHE_DIR = REPO_ROOT / "cache"

PROFILE_PATH = REPO_ROOT / "profile.json"
NATIVE_SHA256_PATH = REPO_ROOT / "NATIVE_SHA256.json"
EXPECTED_PARTITIONS_PATH = APP_ROOT / "expected-15051976.json"

FETCH_OTA_TOOL = REPO_ROOT / "tools" / "fetch_full_ota_partitions.py"
INSPECT_BOOT_TOOL = REPO_ROOT / "tools" / "inspect_boot_image.py"

# Pinned Google full OTA for YOC Android 14 build 15051976 (OTAChecker #2201)
FULL_OTA_URL = (
    "https://android.googleapis.com/packages/ota-api/package/"
    "f504b3fd7088e606bc8eaba9542a03709b474d62.zip"
)

# Validated stock boot.img (64 MiB) for build 15051976
STOCK_BOOT_SIZE = 67108864
STOCK_BOOT_SHA256 = "9573ad1de84af6bef755b6ff355983831e5864e3c40fdc4901d5ccfabcc4d092"

# Deterministic Magisk v30.7 (armeabi-v7a) patched boot.img for stock 15051976
PATCHED_BOOT_SIZE = 67108864
PATCHED_BOOT_SHA256 = "639060ccec7f7419f665a66faf630059606ffb428199a765a64afba8f0fd0cd8"

# Official pinned Magisk v30.7 release
MAGISK_VERSION = "30.7"
MAGISK_PACKAGE = "com.topjohnwu.magisk"
MAGISK_APK_URL = (
    "https://github.com/topjohnwu/Magisk/releases/download/v30.7/Magisk-v30.7.apk"
)
MAGISK_APK_SHA256 = (
    "e0d32d2123532860f97123d927b1bb86c4e08e6fd8a48bfc6b5bee0afae9ebd5"
)

# Android boot properties proving unlocked-orange state
UNLOCKED_BOOT_PROPS = {
    "ro.boot.flash.locked": "0",
    "ro.boot.vbmeta.device_state": "unlocked",
    "ro.boot.verifiedbootstate": "orange",
}

# Android properties captured in receipts and identity bindings
IDENTITY_FIELDS = (
    "ro.product.device",
    "ro.serialno",
    "ro.build.fingerprint",
    "ro.bootloader",
    "ro.boot.slot_suffix",
    "ro.product.cpu.abilist",
    "ro.boot.flash.locked",
    "ro.boot.vbmeta.device_state",
    "ro.boot.verifiedbootstate",
    "sys.boot_completed",
)

# Linux USB udev rules for recovery Fastbootd (4ee0) and bootloader Fastboot (4ee7)
UDEV_RULE_PATH = Path("/etc/udev/rules.d/51-onn-fastboot.rules")
UDEV_RULE_CONTENT = (
    'SUBSYSTEM=="usb", ATTRS{idVendor}=="18d1", ATTRS{idProduct}=="4ee0", MODE="0666"\n'
    'SUBSYSTEM=="usb", ATTRS{idVendor}=="18d1", ATTRS{idProduct}=="4ee7", MODE="0666"\n'
)


def load_profile() -> dict:
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
