"""Direct OP-TEE AVB unlock engine (faithful self-contained port of yoc_unlock.py + onn2026.py).

Rules preserved verbatim from upstream:
  - Strict hardware identity & firmware pinning before and after every TEE call
  - Verify all packaged native files against NATIVE_SHA256.json before touching device
  - Exclusive host-side attempt record (work/devices/<serial-sha256>/unlock-attempt.json)
  - Exclusive on-device durable marker (/data/local/tmp/oe26-avb-.../attempt-consumed)
  - Single write invocation ever, zero automatic retries, zero automatic reboots
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid

from .config import (
    ASSETS_DIR,
    IDENTITY_FIELDS,
    NATIVE_SHA256_PATH,
    UNLOCKED_BOOT_PROPS,
    load_profile,
)
from .transport import AdbDevice, StopError, require, save_json, sha256_file, utc_now


def verify_packaged_files() -> dict[str, str]:
    """Verify every native binary and source file against NATIVE_SHA256.json."""
    entries = json.loads(NATIVE_SHA256_PATH.read_text(encoding="utf-8"))
    verified: dict[str, str] = {}
    for rel_path, expected in entries.items():
        full = ASSETS_DIR / rel_path
        require(full.is_file(), f"Missing packaged file: {rel_path}")
        actual = sha256_file(full)
        require(
            actual == expected,
            f"Packaged file integrity check failed for {rel_path}: "
            f"expected {expected}, got {actual}",
        )
        verified[rel_path] = actual
    return verified


def validate_yoc_identity(
    props: dict[str, str],
    profile: dict | None = None,
    require_unlocked: bool = False,
) -> dict[str, str]:
    """Validate that the connected box matches the exact supported YOC profile."""
    prof = profile or load_profile()
    expected = {
        "ro.product.device": prof["device"],
        "ro.build.fingerprint": prof["fingerprint"],
        "ro.bootloader": prof["bootloader"],
        "ro.boot.slot_suffix": prof["slot"],
    }
    for key, val in expected.items():
        actual = props.get(key, "")
        require(
            actual == val,
            f"Unsupported or changed device property {key}: "
            f"expected '{val}', got '{actual}'",
        )

    serial = props.get("ro.serialno", "")
    require(
        bool(re.fullmatch(prof["serial_prefix"] + r"[A-Za-z0-9]+", serial)),
        f"Unexpected YOC hardware serial '{serial}' (expected prefix '{prof['serial_prefix']}')",
    )

    abilist = props.get("ro.product.cpu.abilist", "").split(",")
    require(
        prof["abi"] in abilist,
        f"Unsupported userspace ABI list: {props.get('ro.product.cpu.abilist', '')}",
    )

    require(
        props.get("ro.gsid.image_running") != "1",
        "Device is running a DSU guest image; return to stock firmware first.",
    )

    if require_unlocked:
        for key, val in UNLOCKED_BOOT_PROPS.items():
            require(
                props.get(key) == val,
                f"Post-reboot unlock property mismatch for {key}: "
                f"expected '{val}', got '{props.get(key, '')}'",
            )
        require(
            props.get("sys.boot_completed") == "1",
            "Android boot is not yet completed (sys.boot_completed != 1).",
        )

    return {k: props.get(k, "") for k in IDENTITY_FIELDS}


def identify_device(
    device: AdbDevice,
    profile: dict | None = None,
    require_unlocked: bool = False,
) -> dict[str, str]:
    props = device.getprops("identify")
    binding = validate_yoc_identity(props, profile=profile, require_unlocked=require_unlocked)
    if device.binding:
        for key in ("ro.product.device", "ro.serialno", "ro.build.fingerprint", "ro.bootloader", "ro.boot.slot_suffix"):
            require(
                device.binding.get(key) == binding.get(key),
                f"Device identity changed mid-session for {key}",
            )
    device.binding = binding
    return props


def parse_native_events(text: str) -> list[dict]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    try:
        events = [json.loads(line) for line in lines]
    except (TypeError, ValueError) as exc:
        raise StopError("Malformed native TEE response; inspect receipts, do not retry.") from exc
    require(
        bool(events) and all(isinstance(row, dict) for row in events),
        "Unexpected native TEE response; inspect receipts, do not retry.",
    )
    return events


def parse_lock_state(text: str) -> int:
    rows = [ev for ev in parse_native_events(text) if ev.get("stage") == "lock_state"]
    require(
        len(rows) == 1
        and rows[0].get("rc") == 0
        and rows[0].get("ret") == "0x00000000"
        and type(rows[0].get("a")) is int
        and rows[0]["a"] in (0, 1),
        f"No valid trusted lock_state response: {text!r}",
    )
    return int(rows[0]["a"])


def read_trusted_lock_state(device: AdbDevice, profile: dict | None = None) -> tuple[int, str]:
    """Read-only AVB TA command 2 probe using verified read_state binary."""
    verify_packaged_files()
    identify_device(device, profile=profile)
    boot = device.boot_id()
    remote = "/data/local/tmp/oe26-avb-read-" + uuid.uuid4().hex
    reader_bin = ASSETS_DIR / "bin/armeabi-v7a/read_state"
    device.shell("mkdir-reader", "mkdir", "-m", "700", remote)
    try:
        device.push_checked(reader_bin, remote + "/read_state")
        device.shell("chmod-reader", "chmod", "700", remote + "/read_state")
        result = device.shell("read-secure-state", remote + "/read_state", timeout=10, check=False)
        identify_device(device, profile=profile)
        require(device.boot_id() == boot, "Kernel boot_id changed during trusted-state read.")
    finally:
        device.shell("remove-reader", "rm", "-f", remote + "/read_state", check=False)
        device.shell("remove-reader-dir", "rmdir", remote, check=False)

    require(
        result["returncode"] == 0 and not result["timed_out"],
        f"Trusted read_state failed (rc={result['returncode']}): {result['stderr'].strip()}",
    )
    return parse_lock_state(result["stdout"]), boot


def unlock_avb_once(
    device: AdbDevice,
    accepted_data_loss: bool,
    profile: dict | None = None,
) -> dict:
    """Perform the single-shot AVB TA unlock write (1 -> 0). Never reboots automatically."""
    require(
        accepted_data_loss,
        "Data loss acknowledgement required before unlocking (factory reset wipes all data).",
    )
    prof = profile or load_profile()
    verify_packaged_files()
    props = identify_device(device, profile=prof)
    state, boot = read_trusted_lock_state(device, profile=prof)

    if state == 0:
        result = {
            "at": utc_now(),
            "already_unlocked": True,
            "write_invocations": 0,
            "boot_id": boot,
            "next": "Reboot and verify orange/unlocked state; do not repeat unlock.",
        }
        save_json(device.s.path / "unlock-result.json", result)
        return result

    require(
        props.get("ro.boot.flash.locked") == "1"
        and props.get("ro.boot.verifiedbootstate") == "green",
        "Locked baseline mismatch (expected flash.locked=1 and verifiedbootstate=green).",
    )

    serial_hash = hashlib.sha256(props["ro.serialno"].encode("utf-8")).hexdigest()
    attempt_path = device.s.work / "devices" / serial_hash / "unlock-attempt.json"
    require(
        not attempt_path.exists(),
        f"An unlock attempt record already exists at {attempt_path}. "
        "Preserve it and inspect receipts; never replay an unlock attempt blindly.",
    )

    remote = "/data/local/tmp/oe26-avb-" + uuid.uuid4().hex
    writer_bin = ASSETS_DIR / "bin/armeabi-v7a/unlock_once"
    device.shell("mkdir-writer", "mkdir", "-m", "700", remote)
    device.push_checked(writer_bin, remote + "/unlock_once")
    device.shell("chmod-writer", "chmod", "700", remote + "/unlock_once")

    identify_device(device, profile=prof)
    require(device.boot_id() == boot, "Boot ID changed before unlock write; aborting.")

    save_json(
        attempt_path,
        {
            "at": utc_now(),
            "binding": device.binding,
            "boot_id": boot,
            "session": str(device.s.path),
            "remote": remote,
            "max_write_invocations": 1,
            "automatic_retry": False,
        },
        exclusive=True,
    )

    args = [
        remote + "/unlock_once",
        "--unlock-once",
        props["ro.serialno"],
        prof["fingerprint"],
        prof["bootloader"],
        device.binding["ro.boot.slot_suffix"],
        boot,
        remote + "/attempt-consumed",
    ]
    result = device.shell("unlock-once", *args, timeout=15, check=False)
    save_json(device.s.path / "unlock-execution.json", result)

    # Re-confirm identity and remove the remote writer binary immediately
    identify_device(device, profile=prof)
    device.shell("remove-writer", "rm", "-f", remote + "/unlock_once", check=False)

    require(
        result["returncode"] == 0 and not result["timed_out"],
        f"Unlock execution uncertain or failed (rc={result['returncode']}). "
        f"Do NOT rerun automatically; inspect {device.s.path}.",
    )

    events = parse_native_events(result["stdout"])
    finish = [e for e in events if e.get("stage") == "finished"]
    require(
        len(finish) == 1
        and finish[0].get("outcome") == 0
        and finish[0].get("write_invocations") == 1,
        f"Unlock completion proof failed: {finish}",
    )

    # Independent read-only verification on the same boot
    new_state, post_boot = read_trusted_lock_state(device, profile=prof)
    require(post_boot == boot, "Kernel boot_id changed after unlock write.")
    require(new_state == 0, f"Independent readback expected lock_state=0, got {new_state}.")

    summary = {
        "at": utc_now(),
        "already_unlocked": False,
        "unlocked_in_tee": True,
        "write_invocations": 1,
        "reboot_invocations": 0,
        "boot_id": boot,
        "secure_lock_state": new_state,
        "binding": device.binding,
    }
    save_json(device.s.path / "unlock-result.json", summary)
    return summary


def verify_post_reboot_unlock(device: AdbDevice, profile: dict | None = None) -> dict:
    """Post-reboot read-only proof: orange/unlocked Android props + TEE lock_state == 0."""
    prof = profile or load_profile()
    props = identify_device(device, profile=prof, require_unlocked=True)
    state, boot = read_trusted_lock_state(device, profile=prof)
    require(state == 0, f"Secure AVB unlock not proved on current boot (state={state}).")
    result = {
        "at": utc_now(),
        "binding": device.binding,
        "boot_id": boot,
        "secure_lock_state": state,
        "unlocked_on_current_boot": True,
        "boot_properties": {k: props.get(k, "") for k in UNLOCKED_BOOT_PROPS},
        "boot_completed": props.get("sys.boot_completed", ""),
        "write_invocations": 0,
        "reboot_invocations": 0,
    }
    save_json(device.s.path / "verify-result.json", result)
    return result
