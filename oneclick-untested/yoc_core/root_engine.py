"""Rooting engine for onn. 4K Streaming Box (YOC) build 15051976.

Implements Phases 3-8 faithfully from docs/ROOT-PROCEDURE.md and docs/FIRMWARE-SOURCES.md:
  1. Extract & SHA-256 verify exact stock boot.img from Google's full OTA
  2. Download & SHA-256 verify official Magisk v30.7 APK
  3. Install APK + unpack armeabi-v7a kit + headless on-device boot_patch.sh
  4. Verify deterministic patched boot_a SHA-256
  5. Flash boot_a via userspace recovery Fastbootd (NEVER bootloader fastboot)
  6. Guide/trigger Magisk EnvFix + grant shell su via DPAD keyevents
  7. Run full 5-part root verification battery
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from .config import (
    EXPECTED_PARTITIONS_PATH,
    FETCH_OTA_TOOL,
    FULL_OTA_URL,
    INSPECT_BOOT_TOOL,
    MAGISK_APK_SHA256,
    MAGISK_APK_URL,
    MAGISK_PACKAGE,
    PATCHED_BOOT_SHA256,
    PATCHED_BOOT_SIZE,
    STOCK_BOOT_SHA256,
    STOCK_BOOT_SIZE,
    UDEV_RULE_CONTENT,
    UDEV_RULE_PATH,
)
from .transport import (
    AdbDevice,
    FastbootDevice,
    Session,
    StopError,
    list_fastboot_devices,
    require,
    save_json,
    sha256_file,
    utc_now,
)


def udev_rules_installed() -> bool:
    if sys.platform != "linux":
        return True
    if not UDEV_RULE_PATH.is_file():
        return False
    text = UDEV_RULE_PATH.read_text(encoding="utf-8", errors="replace")
    return "18d1" in text and "4ee0" in text and "4ee7" in text


def install_udev_rules_linux(prefer_gui_auth: bool = False) -> tuple[bool, str]:
    """Install Linux USB udev rules for fastbootd (18d1:4ee0) and bootloader (18d1:4ee7)."""
    if sys.platform != "linux":
        return True, "Not on Linux; udev rules skipped."
    if udev_rules_installed():
        return True, f"udev rules already present at {UDEV_RULE_PATH}."

    script = (
        f"cat <<'EOF' > {UDEV_RULE_PATH}\n"
        f"{UDEV_RULE_CONTENT}"
        f"EOF\n"
        "udevadm control --reload-rules && udevadm trigger\n"
    )
    elev = None
    if prefer_gui_auth and shutil.which("pkexec"):
        elev = ["pkexec", "sh", "-c", script]
    elif shutil.which("sudo"):
        elev = ["sudo", "sh", "-c", script]
    elif shutil.which("pkexec"):
        elev = ["pkexec", "sh", "-c", script]
    else:
        return False, "Neither pkexec nor sudo found to install udev rules."

    proc = subprocess.run(elev, capture_output=True, text=True, check=False)
    if proc.returncode == 0 and udev_rules_installed():
        return True, f"Installed and reloaded {UDEV_RULE_PATH}."
    return False, (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()


def validate_image_file(path: Path, expected_size: int, expected_sha256: str, label: str) -> None:
    require(path.is_file(), f"Missing {label}: {path}")
    size = path.stat().st_size
    require(
        size == expected_size,
        f"{label} size mismatch: expected {expected_size} bytes, got {size}",
    )
    digest = sha256_file(path)
    require(
        digest == expected_sha256,
        f"{label} SHA-256 mismatch: expected {expected_sha256}, got {digest}",
    )


def ensure_stock_boot_image(session: Session, cache_dir: Path) -> Path:
    """Fetch and validate exact stock boot.img (build 15051976) from Google's full OTA."""
    images_dir = cache_dir / "stock-15051976"
    boot_path = images_dir / "boot.img"

    if boot_path.is_file():
        if (
            boot_path.stat().st_size == STOCK_BOOT_SIZE
            and sha256_file(boot_path) == STOCK_BOOT_SHA256
        ):
            session.log(f"Using cached verified stock boot.img: {boot_path}")
        else:
            session.log("Cached boot.img hash mismatch; removing stale copy and re-fetching...")
            boot_path.unlink()

    if not boot_path.is_file():
        session.log("Fetching stock boot.img from Google full OTA via HTTP range requests...")
        receipt_dir = session.path / "stock-ota-fetch"
        session.run(
            "fetch-stock-boot",
            [
                sys.executable,
                str(FETCH_OTA_TOOL),
                "--url",
                FULL_OTA_URL,
                "--expected",
                str(EXPECTED_PARTITIONS_PATH),
                "--images-dir",
                str(images_dir),
                "--receipt-dir",
                str(receipt_dir),
                "boot",
            ],
            timeout=300,
            check=True,
        )

    validate_image_file(boot_path, STOCK_BOOT_SIZE, STOCK_BOOT_SHA256, "stock boot.img")

    # Confirm generic ramdisk with init lives in boot.img
    inspect_res = session.run(
        "inspect-stock-boot",
        [sys.executable, str(INSPECT_BOOT_TOOL), str(boot_path)],
        timeout=60,
        check=True,
    )
    report = json.loads(inspect_res["stdout"])
    entry = next(iter(report.values()))
    ramdisk_info = entry.get("ramdisk_entries", {})
    require(
        isinstance(ramdisk_info, dict) and ramdisk_info.get("has_init") is True,
        f"Stock boot.img inspection did not confirm generic ramdisk init: {entry}",
    )
    session.log("Verified stock boot.img (64 MiB, SHA-256 exact match, generic ramdisk init confirmed).")
    return boot_path


def ensure_magisk_apk(session: Session, cache_dir: Path) -> Path:
    """Download and SHA-256 verify official Magisk v30.7 APK."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    apk_path = cache_dir / "Magisk-v30.7.apk"
    if apk_path.is_file():
        if sha256_file(apk_path) == MAGISK_APK_SHA256:
            session.log(f"Using cached verified Magisk v30.7 APK: {apk_path}")
            return apk_path
        session.log("Cached Magisk APK hash mismatch; re-downloading...")
        apk_path.unlink()

    session.log(f"Downloading official Magisk v30.7 from {MAGISK_APK_URL}...")
    tmp_path = apk_path.with_suffix(".apk.tmp")
    req = urllib.request.Request(
        MAGISK_APK_URL,
        headers={"User-Agent": "yoc-14-oneclick/1.0"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp, tmp_path.open("wb") as out:
        shutil.copyfileobj(resp, out)

    actual = sha256_file(tmp_path)
    if actual != MAGISK_APK_SHA256:
        tmp_path.unlink(missing_ok=True)
        raise StopError(
            f"Downloaded Magisk APK SHA-256 mismatch: expected {MAGISK_APK_SHA256}, got {actual}"
        )
    tmp_path.replace(apk_path)
    session.log("Verified official Magisk v30.7 APK SHA-256.")
    return apk_path


def extract_magisk_kit(apk_path: Path, kit_dir: Path) -> list[str]:
    """Unpack Magisk v30.7 armeabi-v7a native binaries and shell scripts."""
    require(
        sha256_file(apk_path) == MAGISK_APK_SHA256,
        "Magisk APK SHA-256 does not match pinned v30.7 release.",
    )
    if kit_dir.exists():
        shutil.rmtree(kit_dir)
    kit_dir.mkdir(parents=True, exist_ok=True)

    extracted: list[str] = []
    with zipfile.ZipFile(apk_path, "r") as archive:
        for name in archive.namelist():
            dest = None
            if name.startswith("lib/armeabi-v7a/lib") and name.endswith(".so"):
                dest = name.rsplit("/", 1)[1][3:-3]
            elif name.startswith("assets/") and (
                name.endswith(".sh") or name == "assets/stub.apk"
            ):
                dest = name.split("/", 1)[1]
            if dest is not None:
                require(
                    bool(re.fullmatch(r"[A-Za-z0-9_.-]+", dest)),
                    f"Unexpected filename in Magisk APK: {dest!r}",
                )
                (kit_dir / dest).write_bytes(archive.read(name))
                extracted.append(dest)

    required_files = [
        "busybox",
        "magisk",
        "magiskinit",
        "magiskboot",
        "init-ld",
        "stub.apk",
        "boot_patch.sh",
        "util_functions.sh",
    ]
    missing = [f for f in required_files if not (kit_dir / f).is_file()]
    require(not missing, f"Incomplete Magisk armeabi-v7a kit; missing: {missing}")
    return sorted(extracted)


def install_magisk_and_patch_boot(
    device: AdbDevice,
    stock_boot: Path,
    magisk_apk: Path,
    cache_dir: Path,
) -> Path:
    """Install Magisk v30.7 APK and produce deterministic patched boot.img on-device."""
    validate_image_file(stock_boot, STOCK_BOOT_SIZE, STOCK_BOOT_SHA256, "stock boot.img")

    # Install (or reinstall) the official Magisk app so it's ready for EnvFix & su grant
    device.s.log("Installing Magisk v30.7 APK on device...")
    device.call("install-magisk", "install", "-r", str(magisk_apk), timeout=90, check=True)

    patched_dir = cache_dir / "magisk-patched-15051976"
    patched_dir.mkdir(parents=True, exist_ok=True)
    patched_boot = patched_dir / "new-boot.img"

    if patched_boot.is_file():
        if (
            patched_boot.stat().st_size == PATCHED_BOOT_SIZE
            and sha256_file(patched_boot) == PATCHED_BOOT_SHA256
        ):
            device.s.log(f"Using cached verified patched boot image: {patched_boot}")
            return patched_boot
        patched_boot.unlink()

    kit_dir = cache_dir / "magisk-kit"
    extracted = extract_magisk_kit(magisk_apk, kit_dir)
    device.s.log(f"Extracted Magisk armeabi-v7a kit ({len(extracted)} files).")

    remote_dir = "/data/local/tmp/yoc-magisk-patch"
    device.shell_raw("clean-patch-dir", f"rm -rf {remote_dir} && mkdir -p {remote_dir}")
    try:
        for item in sorted(kit_dir.iterdir()):
            device.push_checked(item, f"{remote_dir}/{item.name}", timeout=60)
        device.push_checked(stock_boot, f"{remote_dir}/boot.img", timeout=120)

        exec_bins = [
            f"{remote_dir}/{b}"
            for b in ("busybox", "magisk", "magiskboot", "magiskinit", "init-ld", "magiskpolicy")
            if (kit_dir / b).is_file()
        ]
        device.shell_raw("chmod-magisk-kit", "chmod 755 " + " ".join(exec_bins))

        device.s.log(
            "Running headless Magisk boot_patch.sh on device "
            "(3 Samsung 'Failed to patch' lines are normal)..."
        )
        patch_cmd = (
            f"cd {remote_dir} && "
            "KEEPVERITY=true KEEPFORCEENCRYPT=true PATCHVBMETAFLAG=false "
            "RECOVERYMODE=false LEGACYSAR=false sh boot_patch.sh boot.img"
        )
        patch_res = device.shell_raw("run-boot-patch", patch_cmd, timeout=180, check=True)
        require(
            "Stock boot image detected" in (patch_res["stdout"] + patch_res["stderr"]),
            "boot_patch.sh output did not confirm 'Stock boot image detected'.",
        )

        device.s.log("Pulling patched new-boot.img from device...")
        device.call(
            "pull-patched-boot",
            "pull",
            f"{remote_dir}/new-boot.img",
            str(patched_boot),
            timeout=120,
            check=True,
        )
    finally:
        device.shell_raw("cleanup-patch-dir", f"rm -rf {remote_dir}", check=False)

    validate_image_file(
        patched_boot,
        PATCHED_BOOT_SIZE,
        PATCHED_BOOT_SHA256,
        "Magisk-patched new-boot.img",
    )
    save_json(
        device.s.path / "magisk-patch-receipt.json",
        {
            "at": utc_now(),
            "stock_boot_sha256": STOCK_BOOT_SHA256,
            "magisk_apk_sha256": MAGISK_APK_SHA256,
            "patched_boot_path": str(patched_boot),
            "patched_boot_size": PATCHED_BOOT_SIZE,
            "patched_boot_sha256": PATCHED_BOOT_SHA256,
        },
    )
    device.s.log(f"Verified patched boot image SHA-256: {PATCHED_BOOT_SHA256}")
    return patched_boot


def flash_boot_a_via_fastbootd(
    device: AdbDevice,
    fastboot_path: str,
    patched_boot: Path,
    poll_timeout: int = 90,
    on_wait: Callable[[str], None] | None = None,
) -> dict:
    """Reboot to userspace Fastbootd and flash ONLY boot_a with strict guards."""
    validate_image_file(
        patched_boot,
        PATCHED_BOOT_SIZE,
        PATCHED_BOOT_SHA256,
        "Magisk-patched new-boot.img",
    )

    device.s.log("Rebooting box into userspace recovery Fastbootd (`adb reboot fastboot`)...")
    # NEVER call `adb reboot bootloader` — that leaves bootonce-bootloader in misc BCB
    device.call("reboot-fastbootd", "reboot", "fastboot", timeout=20, check=True)

    deadline = time.monotonic() + poll_timeout
    fb_serial = None
    while time.monotonic() < deadline:
        found = list_fastboot_devices(fastboot_path)
        if found:
            fb_serial = found[0][0]
            break
        if on_wait:
            on_wait("Waiting for USB Fastbootd device (18d1:4ee0)...")
        time.sleep(2.0)

    require(
        fb_serial is not None,
        "Timed out waiting for USB Fastbootd device. Ensure the USB data cable is connected "
        "and udev rules (/etc/udev/rules.d/51-onn-fastboot.rules) are installed.",
    )
    device.s.log(f"Detected Fastboot device: {fb_serial}")

    fb = FastbootDevice(device.s, fastboot_path, serial=fb_serial)
    is_userspace = fb.getvar("is-userspace").lower()
    require(
        is_userspace == "yes",
        f"Refusing to flash: expected userspace fastbootd (is-userspace=yes), got '{is_userspace}'.",
    )
    current_slot = fb.getvar("current-slot").lower()
    require(
        current_slot == "a",
        f"Refusing to flash: expected current-slot=a, got '{current_slot}'.",
    )

    device.s.log("Flashing boot_a via Fastbootd (64 MiB)...")
    fb.call("flash-boot-a", "flash", "boot_a", str(patched_boot), timeout=120, check=True)

    receipt = {
        "at": utc_now(),
        "fastboot_serial": fb_serial,
        "is_userspace": is_userspace,
        "current_slot": current_slot,
        "partition": "boot_a",
        "image": str(patched_boot),
        "size": PATCHED_BOOT_SIZE,
        "sha256": PATCHED_BOOT_SHA256,
    }
    save_json(device.s.path / "fastbootd-flash-receipt.json", receipt)

    device.s.log("Flash succeeded. Rebooting back into Android TV...")
    fb.call("fastboot-reboot", "reboot", timeout=30, check=True)
    return receipt


def launch_magisk_foreground(device: AdbDevice) -> None:
    """Wake the TV display and bring the Magisk app to the foreground."""
    device.shell_raw("wake-display", "input keyevent 224", check=False)
    time.sleep(0.8)
    device.shell_raw("stop-magisk", f"am force-stop {MAGISK_PACKAGE}", check=False)
    time.sleep(0.5)
    device.shell_raw(
        "launch-magisk",
        f"monkey -p {MAGISK_PACKAGE} -c android.intent.category.LAUNCHER 1",
        check=False,
    )


def grant_shell_superuser(device: AdbDevice, keyevent_delay: float = 3.5) -> bool:
    """Trigger `su -c id` with Magisk foreground and drive Grant via DPAD keyevents."""
    launch_magisk_foreground(device)
    time.sleep(2.5)

    device.s.log("Triggering `su -c id` and sending DPAD_RIGHT + DPAD_CENTER after 3.5s...")
    proc = subprocess.Popen(
        [device.adb, "-s", device.target, "shell", "su", "-c", "id"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        time.sleep(keyevent_delay)
        if proc.poll() is None:
            device.shell_raw("su-dpad-right", "input keyevent 22", check=False)
            time.sleep(0.4)
            device.shell_raw("su-dpad-center", "input keyevent 23", check=False)
        stdout, stderr = proc.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()

    save_json(
        device.s.path / "su-grant-attempt.json",
        {
            "at": utc_now(),
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
        },
    )
    return proc.returncode == 0 and "uid=0(root)" in stdout


def run_verification_battery(device: AdbDevice) -> dict:
    """Execute the full 5-part root verification battery from docs/ROOT-PROCEDURE.md."""
    su_id = device.shell_raw("verify-su-id", "su -c id", timeout=15, check=True)["stdout"].strip()
    require("uid=0(root)" in su_id, f"Root shell verification failed: {su_id!r}")

    policies = device.shell_raw(
        "verify-su-policies",
        'su -c "magisk --sqlite \\"select * from policies\\""',
        timeout=15,
        check=True,
    )["stdout"].strip()
    require(
        "uid=2000|policy=2|until=0" in policies,
        f"Expected permanent Allow policy for shell (uid=2000), got: {policies!r}",
    )

    magisk_dir = device.shell_raw(
        "verify-magisk-dir",
        'su -c "ls /data/adb/magisk"',
        timeout=15,
        check=True,
    )["stdout"].strip()
    require(
        "magiskboot" in magisk_dir and "busybox" in magisk_dir,
        f"/data/adb/magisk looks incomplete: {magisk_dir!r}",
    )

    device.s.log("Reading back /dev/block/by-name/boot_a to verify SHA-256...")
    readback_out = device.shell_raw(
        "verify-boot-a-readback",
        'su -c "dd if=/dev/block/by-name/boot_a bs=4M 2>/dev/null | sha256sum"',
        timeout=60,
        check=True,
    )["stdout"].strip()
    readback_hash = readback_out.split()[0].lower() if readback_out else ""
    require(
        readback_hash == PATCHED_BOOT_SHA256,
        f"boot_a readback SHA-256 mismatch: expected {PATCHED_BOOT_SHA256}, got {readback_hash}",
    )

    vbs = device.text("verify-vbs", "getprop", "ro.boot.verifiedbootstate")
    slot = device.text("verify-slot", "getprop", "ro.boot.slot_suffix")
    require(vbs == "orange", f"Expected verifiedbootstate=orange, got {vbs!r}")
    require(slot == "_a", f"Expected slot_suffix=_a, got {slot!r}")

    result = {
        "at": utc_now(),
        "su_id": su_id,
        "policies": policies,
        "magisk_dir_entries": magisk_dir.split(),
        "boot_a_sha256": readback_hash,
        "boot_a_matches_patched": True,
        "verifiedbootstate": vbs,
        "slot_suffix": slot,
        "all_checks_passed": True,
    }
    save_json(device.s.path / "root-verify-result.json", result)
    return result
