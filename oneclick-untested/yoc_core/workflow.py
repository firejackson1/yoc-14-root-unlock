"""Resumable 8-stage state-machine workflow bridging GUI and CLI interfaces."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from .config import (
    CACHE_DIR,
    MAGISK_PACKAGE,
    PATCHED_BOOT_SHA256,
    STOCK_BOOT_SHA256,
    UNLOCKED_BOOT_PROPS,
    WORK_DIR,
    load_profile,
)
from .root_engine import (
    ensure_magisk_apk,
    ensure_stock_boot_image,
    flash_boot_a_via_fastbootd,
    grant_shell_superuser,
    install_magisk_and_patch_boot,
    install_udev_rules_linux,
    launch_magisk_foreground,
    run_verification_battery,
    udev_rules_installed,
)
from .transport import (
    AdbDevice,
    Session,
    StopError,
    adb_connect,
    find_tool,
    list_adb_devices,
    require,
)
from .unlock_engine import (
    identify_device,
    read_trusted_lock_state,
    unlock_avb_once,
    verify_packaged_files,
    verify_post_reboot_unlock,
)

STAGES: list[tuple[str, str]] = [
    ("preflight", "1. Host Preflight & Package Integrity"),
    ("detect", "2. Connect & Verify YOC Device"),
    ("unlock", "3. Direct OP-TEE AVB Unlock"),
    ("factory_reset", "4. Factory Reset & Reconnect (TV Pause)"),
    ("stock_boot", "5. Fetch & Verify Stock boot.img"),
    ("patch_boot", "6. Install Magisk v30.7 & Patch boot.img"),
    ("flash_boot", "7. Flash boot_a via USB Fastbootd"),
    ("finish_root", "8. Magisk EnvFix, Shell su Grant & Verify"),
]


@dataclass
class DeviceProbe:
    target: str
    serial: str
    device: str
    fingerprint: str
    bootloader: str
    slot: str
    verified_boot_state: str
    flash_locked: str
    vbmeta_state: str
    tee_lock_state: int
    magisk_installed: bool
    su_binary_present: bool
    recommended_stage: str
    summary: str


@dataclass
class WorkflowCallbacks:
    log: Callable[[str], None]
    set_stage: Callable[[str, str], None]  # (stage_id, status: pending|running|done|waiting|error|skipped)
    confirm: Callable[[str, str], bool]    # (title, body) -> True if user accepts
    pause: Callable[[str, str], bool]      # (title, body) -> True to continue, False to cancel
    is_cancelled: Callable[[], bool] = field(default=lambda: False)


class YocWorkflow:
    """High-level resumable orchestrator for unlocking and rooting the YOC."""

    def __init__(
        self,
        callbacks: WorkflowCallbacks,
        adb_override: str | None = None,
        fastboot_override: str | None = None,
        prefer_gui_auth: bool = False,
    ) -> None:
        self.cb = callbacks
        self.adb_path = find_tool("adb", adb_override)
        self.fastboot_path = find_tool("fastboot", fastboot_override)
        self.prefer_gui_auth = prefer_gui_auth
        self.profile = load_profile()

    def _check_cancel(self) -> None:
        if self.cb.is_cancelled():
            raise StopError("Cancelled by user.")

    def check_host_tools(self) -> dict:
        verified = verify_packaged_files()
        return {
            "adb": self.adb_path,
            "fastboot": self.fastboot_path,
            "udev_ok": udev_rules_installed(),
            "packaged_files_verified": len(verified),
        }

    def probe_device(self, target: str) -> DeviceProbe:
        """Read-only probe of connected YOC; never runs `su` to avoid triggering auto-deny."""
        require(bool(self.adb_path), "adb not found in PATH.")
        session = Session(WORK_DIR, "probe", logger=self.cb.log)
        device = AdbDevice(session, target, self.adb_path)
        props = identify_device(device, profile=self.profile)
        tee_state, _boot = read_trusted_lock_state(device, profile=self.profile)

        pkg_res = device.shell_raw("check-magisk-pkg", f"pm path {MAGISK_PACKAGE}", check=False)
        magisk_installed = pkg_res["returncode"] == 0 and "package:" in pkg_res["stdout"]

        su_res = device.shell_raw(
            "check-su-path",
            "test -x /system_ext/bin/su -o -x /debug_ramdisk/su && echo YES || echo NO",
            check=False,
        )
        su_present = "YES" in su_res["stdout"]

        vbs = props.get("ro.boot.verifiedbootstate", "")
        fl = props.get("ro.boot.flash.locked", "")
        vbmeta = props.get("ro.boot.vbmeta.device_state", "")

        is_orange = (
            vbs == UNLOCKED_BOOT_PROPS["ro.boot.verifiedbootstate"]
            and fl == UNLOCKED_BOOT_PROPS["ro.boot.flash.locked"]
            and vbmeta == UNLOCKED_BOOT_PROPS["ro.boot.vbmeta.device_state"]
        )

        if tee_state == 1:
            rec = "unlock"
            summary = "Locked (green, TEE state=1). Ready to run AVB unlock."
        elif tee_state == 0 and not is_orange:
            rec = "factory_reset"
            summary = "Unlocked in TEE (state=0) but still on pre-reboot boot. Reboot & factory reset needed."
        elif tee_state == 0 and is_orange and su_present:
            rec = "finish_root"
            summary = "Unlocked (orange) and su binary already mounted. Ready for EnvFix/su grant & verification."
        else:
            rec = "stock_boot"
            summary = "Unlocked (orange, TEE state=0). Ready to fetch stock boot.img, patch with Magisk, and flash."

        return DeviceProbe(
            target=target,
            serial=props.get("ro.serialno", ""),
            device=props.get("ro.product.device", ""),
            fingerprint=props.get("ro.build.fingerprint", ""),
            bootloader=props.get("ro.bootloader", ""),
            slot=props.get("ro.boot.slot_suffix", ""),
            verified_boot_state=vbs,
            flash_locked=fl,
            vbmeta_state=vbmeta,
            tee_lock_state=tee_state,
            magisk_installed=magisk_installed,
            su_binary_present=su_present,
            recommended_stage=rec,
            summary=summary,
        )

    def wait_for_adb_reconnect(
        self,
        original_target: str,
        expect_orange: bool = False,
        timeout_seconds: int = 900,
    ) -> str:
        """Poll ADB until the box reconnects (handles both USB and Wi-Fi targets)."""
        is_wifi = ":" in original_target
        deadline = time.monotonic() + timeout_seconds
        last_log = 0.0
        while time.monotonic() < deadline:
            self._check_cancel()
            if is_wifi:
                adb_connect(self.adb_path, original_target)
            devices = list_adb_devices(self.adb_path)
            candidates = [s for s, st in devices if st == "device"]
            # Prefer original target if present, else any connected USB device
            ordered = (
                [original_target] + [c for c in candidates if c != original_target]
                if original_target in candidates
                else candidates
            )
            for cand in ordered:
                try:
                    probe_sess = Session(WORK_DIR, "wait-probe")
                    dev = AdbDevice(probe_sess, cand, self.adb_path)
                    props = identify_device(dev, profile=self.profile, require_unlocked=expect_orange)
                    if props.get("sys.boot_completed") == "1":
                        return cand
                except StopError:
                    continue
            now = time.monotonic()
            if now - last_log >= 10:
                self.cb.log("Waiting for YOC to come back online on ADB...")
                last_log = now
            time.sleep(3.0)
        raise StopError("Timed out waiting for YOC to reconnect on ADB.")

    def run_full_workflow(self, initial_target: str) -> dict:
        """Execute the full resumable unlock + root pipeline with human checkpoints."""
        session = Session(WORK_DIR, "oneclick", logger=self.cb.log)
        self.cb.log(f"Session receipts directory: {session.path}")

        # --- Stage 1: Preflight ---
        self.cb.set_stage("preflight", "running")
        self._check_cancel()
        require(bool(self.adb_path), "adb not found. Install android-tools-adb / platform-tools.")
        require(bool(self.fastboot_path), "fastboot not found. Install android-tools-fastboot / platform-tools.")
        verified = verify_packaged_files()
        self.cb.log(f"Verified {len(verified)} packaged native files against NATIVE_SHA256.json.")

        if not udev_rules_installed():
            self.cb.log("Linux USB udev rules for Fastbootd (18d1:4ee0 / 4ee7) are not installed.")
            if self.cb.confirm(
                "Install Linux USB udev rules?",
                "Fastbootd flashing requires USB permission for Google/Amlogic IDs 18d1:4ee0 and 18d1:4ee7.\n\n"
                "Install /etc/udev/rules.d/51-onn-fastboot.rules now (requires admin password)?",
            ):
                ok, msg = install_udev_rules_linux(prefer_gui_auth=self.prefer_gui_auth)
                self.cb.log(msg)
                require(ok, f"Failed to install udev rules: {msg}")
        self.cb.set_stage("preflight", "done")

        # --- Stage 2: Detect & Probe ---
        self.cb.set_stage("detect", "running")
        self._check_cancel()
        target = initial_target
        probe = self.probe_device(target)
        self.cb.log(f"Detected {probe.device} ({probe.serial}), slot={probe.slot}, boot={probe.verified_boot_state}, TEE={probe.tee_lock_state}")
        self.cb.log(f"Status: {probe.summary}")
        self.cb.set_stage("detect", "done")

        device = AdbDevice(session, target, self.adb_path)

        # --- Stage 3: Unlock ---
        if probe.recommended_stage == "unlock":
            self.cb.set_stage("unlock", "waiting")
            accepted = self.cb.confirm(
                "Confirm Bootloader Unlock & Factory Reset",
                f"Device: onn. 4K Streaming Box ({probe.device}, {probe.serial})\n"
                f"Build:  {probe.fingerprint}\n\n"
                "WARNING — DATA LOSS & BRICK RISK:\n"
                "• Unlocking flips the AVB lock state in OP-TEE (1 → 0).\n"
                "• The next reboot will FACTORY RESET the device, wiping all apps, accounts, and data.\n"
                "• Proceed with the single-shot AVB unlock?",
            )
            require(accepted, "User declined data-loss acknowledgement; stopping safely.")
            self.cb.set_stage("unlock", "running")
            unlock_res = unlock_avb_once(device, accepted_data_loss=True, profile=self.profile)
            self.cb.log(
                f"AVB unlock succeeded! write_invocations={unlock_res['write_invocations']}, "
                f"secure_lock_state={unlock_res.get('secure_lock_state', 0)}"
            )
            self.cb.set_stage("unlock", "done")
            need_factory_reset = True
        else:
            self.cb.log("Skipping AVB unlock write (TEE lock_state is already 0).")
            self.cb.set_stage("unlock", "skipped")
            need_factory_reset = probe.recommended_stage == "factory_reset"

        # --- Stage 4: Factory Reset & Reconnect (TV Pause #1) ---
        if need_factory_reset:
            self.cb.set_stage("factory_reset", "waiting")
            self.cb.log("Ready for factory reset reboot.")
            if self.cb.confirm(
                "Reboot box now to start factory reset?",
                "The AVB unlock is written in OP-TEE. Now the box must reboot to perform its mandatory factory reset.\n\n"
                "Click Yes to run `adb reboot` now (or No if you prefer to unplug/replug power yourself).",
            ):
                device.call("manual-unlock-reboot", "reboot", timeout=15, check=False)

            cont = self.cb.pause(
                "TV Action Required: Complete Factory Reset & Re-enable ADB",
                "On your TV:\n"
                "1. Confirm the Android Recovery factory data wipe if prompted.\n"
                "2. Finish first-time Android TV setup and reconnect to Wi-Fi/Ethernet.\n"
                "3. Re-enable Developer Options → USB Debugging.\n"
                "4. Keep the USB cable connected and approve 'Allow USB debugging?' on the TV.\n\n"
                "Click Continue once USB Debugging is enabled and approved.",
            )
            require(cont, "Stopped at factory reset checkpoint. Re-run anytime to resume.")
            self.cb.set_stage("factory_reset", "running")
            target = self.wait_for_adb_reconnect(target, expect_orange=True)
            device = AdbDevice(session, target, self.adb_path)
            verify_post_reboot_unlock(device, profile=self.profile)
            self.cb.log(f"Post-reboot unlock verified on {target}: orange, unlocked, TEE state=0.")
            self.cb.set_stage("factory_reset", "done")
        else:
            verify_post_reboot_unlock(device, profile=self.profile)
            self.cb.log("Verified unlocked-orange state on current boot.")
            self.cb.set_stage("factory_reset", "skipped")

        # --- Stage 5: Fetch & Verify Stock boot.img ---
        self.cb.set_stage("stock_boot", "running")
        self._check_cancel()
        stock_boot = ensure_stock_boot_image(session, CACHE_DIR)
        self.cb.log(f"Stock boot.img verified: {STOCK_BOOT_SHA256}")
        self.cb.set_stage("stock_boot", "done")

        # --- Stage 6: Download Magisk v30.7 & Patch boot.img ---
        self.cb.set_stage("patch_boot", "running")
        self._check_cancel()
        magisk_apk = ensure_magisk_apk(session, CACHE_DIR)
        patched_boot = install_magisk_and_patch_boot(device, stock_boot, magisk_apk, CACHE_DIR)
        self.cb.log(f"Patched boot image verified: {PATCHED_BOOT_SHA256}")
        self.cb.set_stage("patch_boot", "done")

        # --- Stage 7: Flash boot_a via USB Fastbootd ---
        # Skip flashing only if su is already mounted and user wants to skip
        skip_flash = False
        if probe.su_binary_present:
            skip_flash = self.cb.confirm(
                "su binary already detected — skip flashing boot_a?",
                "A root `su` binary is already present on this box.\n\n"
                "Click Yes to skip re-flashing boot_a and proceed directly to verification.\n"
                "Click No to re-flash the verified Magisk-patched boot_a via Fastbootd.",
            )

        if skip_flash:
            self.cb.set_stage("flash_boot", "skipped")
        else:
            self.cb.set_stage("flash_boot", "waiting")
            ok_flash = self.cb.confirm(
                "Ready to Flash boot_a via USB Fastbootd",
                f"Verified patched image:\n  SHA-256: {PATCHED_BOOT_SHA256}\n  Size:    64 MiB\n\n"
                "Ensure the YOC is connected to this Linux machine with a USB data cable.\n"
                "This writes ONLY partition `boot_a` via recovery Fastbootd.\n\n"
                "Proceed to reboot into Fastbootd and flash `boot_a`?",
            )
            require(ok_flash, "User cancelled before flashing boot_a.")
            self.cb.set_stage("flash_boot", "running")
            flash_boot_a_via_fastbootd(
                device,
                self.fastboot_path,
                patched_boot,
                on_wait=self.cb.log,
            )
            self.cb.log("Waiting for Android TV to finish booting after flash...")
            time.sleep(10)
            target = self.wait_for_adb_reconnect(target, expect_orange=True)
            device = AdbDevice(session, target, self.adb_path)
            self.cb.log(f"Device booted cleanly and reconnected on {target}.")
            self.cb.set_stage("flash_boot", "done")

        # --- Stage 8: Magisk EnvFix, Shell su Grant & Full Verification ---
        self.cb.set_stage("finish_root", "running")
        self._check_cancel()

        # Check if /system_ext/bin/su is mounted (means EnvFix already ran)
        su_mounted = (
            "YES"
            in device.shell_raw(
                "check-su-mounted",
                "test -x /system_ext/bin/su && echo YES || echo NO",
                check=False,
            )["stdout"]
        )
        if not su_mounted:
            self.cb.set_stage("finish_root", "waiting")
            self.cb.log("Launching Magisk on TV for first-boot EnvFix...")
            launch_magisk_foreground(device)
            cont = self.cb.pause(
                "TV Action Required: Confirm Magisk Additional Setup",
                "Magisk has been opened on your TV.\n\n"
                "1. When 'Requires additional setup — proceed and reboot?' appears, click OK with your remote.\n"
                "   (If it didn't pop up, open Settings → Apps → See all apps → Magisk → Open.)\n"
                "2. Wait for the box to reboot back to the Android TV home screen.\n\n"
                "Click Continue once the box has finished rebooting.",
            )
            require(cont, "Stopped at Magisk EnvFix checkpoint. Re-run anytime to resume.")
            self.cb.set_stage("finish_root", "running")
            target = self.wait_for_adb_reconnect(target, expect_orange=True)
            device = AdbDevice(session, target, self.adb_path)

        # Grant shell superuser (auto DPAD keyevent 22 + 23)
        granted = grant_shell_superuser(device)
        if not granted:
            self.cb.set_stage("finish_root", "waiting")
            retry = self.cb.pause(
                "Grant Shell Superuser in Magisk",
                "Automated DPAD grant did not complete (Shell may have a saved Deny rule).\n\n"
                "On your TV:\n"
                "1. Open Magisk → Superuser tab.\n"
                "2. If '[SharedUID] Shell' is listed, open it → Revoke → confirm.\n"
                "3. Keep Magisk open in the foreground, then click Continue to re-send the grant.",
            )
            require(retry, "Stopped before su grant. Re-run to finish verification.")
            self.cb.set_stage("finish_root", "running")
            granted = grant_shell_superuser(device)
            require(
                granted,
                "Shell superuser (`su -c id`) still denied. Grant `[SharedUID] Shell` in Magisk Superuser tab and re-run.",
            )

        self.cb.log("Shell superuser granted! Running final 5-point verification battery...")
        verify_res = run_verification_battery(device)
        self.cb.log(f"ALL CHECKS PASSED: {verify_res['su_id']}")
        self.cb.log(f"boot_a SHA-256 readback: {verify_res['boot_a_sha256']} (exact match)")
        self.cb.log(f"Receipts saved in: {session.path}")
        self.cb.set_stage("finish_root", "done")
        return verify_res
