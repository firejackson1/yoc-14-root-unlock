# onn. 4K Streaming Box (YOC) — direct AVB unlock
Before You Start (Read First)
Exact supported device & build only:
Device: Walmart onn. 4K Streaming Box (YOC, serial starting with GUSA) — not the 4K Pro (jarvis/jarvis2).
Firmware: Android 14 URO4.260304.011.B1 / 15051976
Fingerprint: onn/onn_4k_gtv/YOC:14/URO4.260304.011.B1/15051976:user/release-keys
Bootloader: 01.01.260306.163417
Active slot: _a
Data loss: Unlocking triggers an automatic factory reset on the next reboot. Back up anything you need beforehand.
Brick risk: Never flash a boot.img whose size or SHA-256 hash does not match the exact values below, and do not use images from other models or Android 12 guides (vendor_boot is not the target on Android 14).
What you need:
A Linux host (Debian/Ubuntu recommended) with python3, git, adb, and fastboot (Android platform-tools).
The YOC connected to a TV with its remote and steady power.
A USB data cable connecting the YOC to your Linux host (required in Phase 4 for fastbootd; earlier steps work over Wi-Fi ADB or USB).
The official Magisk v30.7 APK downloaded from topjohnwu/Magisk releases.
Phase 1: Prepare the Box and Linux Host

Enable ADB debugging on the onn. 4K box (TV):

Open Settings → System → About.
Highlight Android TV OS build and click it 7 times to enable Developer options.
Go to Settings → System → Developer options and turn on USB debugging.
(If using Wi-Fi ADB) Note the box's IP address under Settings → Network & Internet.

Clone both required repositories side-by-side on your Linux host:

Important: yoc_unlock.py imports onn2026.py from ../onn-4k-pro-2026-unlock-root, so both repos must live in the same parent folder.

bash
mkdir -p ~/yoc-root && cd ~/yoc-root
git clone https://github.com/openensemble/onn-4k-pro-2026-unlock-root.git
git clone https://github.com/firejackson1/yoc-14-root-unlock.git
cd yoc-14-root-unlock

Connect ADB and approve the prompt on your TV:

bash
# If connecting over Wi-Fi (skip if connected via USB):
adb connect <BOX_IP>:5555
adb devices

Accept "Allow USB debugging?" on your TV screen.

Set convenience variables and verify exact device identity:

bash
ADB="$(which adb)"
TARGET="<BOX_IP>:5555"   # or your USB device serial from `adb devices`
adb -s "$TARGET" shell getprop ro.product.device
adb -s "$TARGET" shell getprop ro.serialno
adb -s "$TARGET" shell getprop ro.build.fingerprint
adb -s "$TARGET" shell getprop ro.bootloader
adb -s "$TARGET" shell getprop ro.boot.slot_suffix

Confirm they match YOC, GUSA..., onn/onn_4k_gtv/YOC:14/URO4.260304.011.B1/15051976:user/release-keys, 01.01.260306.163417, and _a. Stop here if anything differs.

Phase 2: Unlock AVB (Direct Trusted-Service Unlock)

This flips the OP-TEE AVB lock state from 1 (locked) to 0 (unlocked) directly from a normal ADB shell—no fastboot flashing unlock or button menu is needed.

Verify the packaged binaries (offline check):

bash
python3 yoc_unlock.py --adb "$ADB" --target "$TARGET" verify-files

Confirm the output shows "packaged_inputs_verified": true.

Execute the one-shot unlock write:

bash
python3 yoc_unlock.py --adb "$ADB" --target "$TARGET" unlock --accept-data-loss
The tool writes once, verifies the readback, removes its remote binary, saves receipts under work/, and does not reboot.
If it prints STOP: or exits non-zero, do not rerun it—inspect the receipt JSON in work/ first.

Manually reboot and complete the factory reset:

Reboot the box (adb -s "$TARGET" reboot or power-cycle it).
On the TV, confirm the Android Recovery factory data wipe if prompted.
Complete first-time Android TV setup, reconnect to your network, and re-enable Developer options → USB debugging.
Reconnect ADB (adb connect <BOX_IP>:5555 if on Wi-Fi) and accept the TV debugging prompt again.

Verify that the unlock persisted after reboot:

bash
python3 yoc_unlock.py --adb "$ADB" --target "$TARGET" verify

Confirm the output reports "unlocked_on_current_boot": true, "secure_lock_state": 0, ro.boot.verifiedbootstate=orange, ro.boot.flash.locked=0, and ro.boot.vbmeta.device_state=unlocked.

Phase 3: Download & Verify the Exact Stock boot.img

Instead of downloading the full 885 MB OTA zip, the repo's script pulls only boot.img from Google's signed full OTA via HTTP range requests and verifies every block and SHA-256 hash.

Create the expected-hash validation file (values from docs/FIRMWARE-SOURCES.md):

bash
cat > expected-15051976.json <<'EOF'
{
  "boot": {
    "size": 67108864,
    "sha256": "9573ad1de84af6bef755b6ff355983831e5864e3c40fdc4901d5ccfabcc4d092"
  }
}
EOF

Extract boot.img from Google's full OTA for build 15051976:

bash
python3 tools/fetch_full_ota_partitions.py \
  --url "https://android.googleapis.com/packages/ota-api/package/f504b3fd7088e606bc8eaba9542a03709b474d62.zip" \
  --expected expected-15051976.json \
  --images-dir cache/stock-15051976 \
  --receipt-dir work/stock-fetch \
  boot

Inspect and verify the stock image:

bash
python3 tools/inspect_boot_image.py cache/stock-15051976/boot.img
sha256sum cache/stock-15051976/boot.img

Confirm:

Size is 67108864 bytes (64 MiB).
SHA-256 is 9573ad1de84af6bef755b6ff355983831e5864e3c40fdc4901d5ccfabcc4d092.
has_init is true (confirms the generic ramdisk lives in boot).
Keep cache/stock-15051976/boot.img as your rollback backup.
Phase 4: Patch boot.img Headlessly On-Device with Magisk v30.7

This Android TV build has no system file picker (DocumentsUI), so you run Magisk's own boot_patch.sh directly via ADB. Because the YOC has a 32-bit userland (armeabi-v7a, no linker64) on an arm64 kernel, you must use the armeabi-v7a kit from the APK.

Place Magisk-v30.7.apk in your yoc-14-root-unlock folder and install it on the box:

bash
adb -s "$TARGET" install Magisk-v30.7.apk

Unpack the armeabi-v7a binaries + scripts from the APK and push them with boot.img to the box:

bash
python3 - <<'PY'
import pathlib, zipfile
out = pathlib.Path("cache/magisk-kit")
out.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile("Magisk-v30.7.apk") as z:
    for name in z.namelist():
        dest = None
        if name.startswith("lib/armeabi-v7a/lib") and name.endswith(".so"):
            dest = name.rsplit("/", 1)[1][3:-3]
        elif name.startswith("assets/") and (name.endswith(".sh") or name == "assets/stub.apk"):
            dest = name.split("/", 1)[1]
        if dest:
            (out / dest).write_bytes(z.read(name))
print("Extracted:", sorted(p.name for p in out.iterdir()))
PY
cp cache/stock-15051976/boot.img cache/magisk-kit/boot.img
adb -s "$TARGET" shell "rm -rf /data/local/tmp/magisk-patch && mkdir -p /data/local/tmp/magisk-patch"
adb -s "$TARGET" push cache/magisk-kit/. /data/local/tmp/magisk-patch/
adb -s "$TARGET" shell "chmod +x /data/local/tmp/magisk-patch/busybox /data/local/tmp/magisk-patch/magiskboot /data/local/tmp/magisk-patch/magiskinit /data/local/tmp/magisk-patch/magisk /data/local/tmp/magisk-patch/init-ld /data/local/tmp/magisk-patch/magiskpolicy"

Run boot_patch.sh on the device:

bash
adb -s "$TARGET" shell 'cd /data/local/tmp/magisk-patch && KEEPVERITY=true KEEPFORCEENCRYPT=true PATCHVBMETAFLAG=false RECOVERYMODE=false LEGACYSAR=false sh boot_patch.sh boot.img'
Look for Stock boot image detected and exit code 0.
Normal warning: Three Failed to patch lines will appear—these are Samsung-specific kernel patches (RKP/defex/PROCA) that do not apply to Amlogic. The kernel stays byte-identical to stock.

Pull the patched image back to your host and verify its deterministic hash:

bash
mkdir -p cache/magisk-patched-15051976
adb -s "$TARGET" pull /data/local/tmp/magisk-patch/new-boot.img cache/magisk-patched-15051976/new-boot.img
ls -l cache/magisk-patched-15051976/new-boot.img
sha256sum cache/magisk-patched-15051976/new-boot.img

Stop if these do not match exactly:

Size: 67108864 bytes
SHA-256: 639060ccec7f7419f665a66faf630059606ffb428199a765a64afba8f0fd0cd8
Phase 5: Flash boot_a via Recovery Fastbootd (USB Required)

Critical: Use userspace fastbootd (adb reboot fastboot), not bootloader fastboot (adb reboot bootloader). Bootloader fastboot stays independently locked (unlocked: no) and refuses writes.

Add Linux USB udev rules so fastboot has device permission:

bash
sudo tee /etc/udev/rules.d/51-onn-fastboot.rules <<'EOF'
SUBSYSTEM=="usb", ATTRS{idVendor}=="18d1", ATTRS{idProduct}=="4ee0", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="18d1", ATTRS{idProduct}=="4ee7", MODE="0666"
EOF
sudo udevadm control --reload-rules && sudo udevadm trigger

Connect the YOC to your Linux host with a USB data cable and reboot into Fastbootd:

bash
adb -s "$TARGET" reboot fastboot

Wait ~15–30 seconds for ADB to drop and fastbootd to enumerate over USB.

Confirm Fastbootd + slot a, flash boot_a, and reboot:

bash
fastboot devices
fastboot getvar is-userspace     # MUST return: yes
fastboot getvar current-slot     # MUST return: a
fastboot flash boot_a cache/magisk-patched-15051976/new-boot.img
fastboot reboot
Phase 6: First-Boot Magisk Environment Fix

Because the boot image was patched and flashed headlessly, /data/adb/magisk is empty on first boot and su is not mounted yet.

Wait for Android TV to finish booting.
On the TV, open Settings → Apps → See all apps → Magisk → Open (Magisk may not appear on the home screen). If it was already open, force-stop and reopen it.
When Magisk displays "Requires additional setup — proceed and reboot?", select OK.
This copies Magisk's v30.7 armeabi-v7a binaries into /data/adb/magisk (no partition writes) and reboots the box.
Wait for the box to boot back into Android TV and reconnect ADB.
Phase 7: Grant Shell Superuser (su)

Two Android 14 quirks apply here:

Magisk's superuser prompt has a 10-second countdown that auto-denies and permanently saves the Deny rule if missed.
Tapjacking protection (suTapjack) hides the prompt from accessibility tools (uiautomator).
Clear any existing Deny rule (if you already tried su earlier):
On the TV, open Magisk → Superuser tab.
If a [SharedUID] Shell entry exists, open it → Revoke → confirm.
Trigger the prompt with Magisk in the foreground on the TV:
bash
adb -s "$TARGET" shell su -c id
Approve the prompt within ~3.5 seconds (wait ~1–3 seconds after it appears for the Grant button to become active):
Using your TV remote: Press Right (moves focus from Deny → Grant), then Select/OK.
Or from a second terminal on your Linux host (~3.5 s after firing su -c id):
bash
adb -s "$TARGET" shell input keyevent 22   # DPAD_RIGHT (Deny -> Grant)
adb -s "$TARGET" shell input keyevent 23   # DPAD_CENTER (Click Grant)
Phase 8: Final Verification

Run these checks to confirm persistent root and a byte-exact flash:

bash
# 1. Confirm root shell
adb -s "$TARGET" shell su -c id
# Expected: uid=0(root) gid=0(root) groups=0(root) context=u:r:magisk:s0
# 2. Confirm permanent Allow policy for shell (uid 2000)
adb -s "$TARGET" shell 'su -c "magisk --sqlite \"select * from policies\""'
# Expected: uid=2000|policy=2|until=0|logging=1|notification=1
# 3. Confirm Magisk binaries exist in /data/adb/magisk
adb -s "$TARGET" shell 'su -c "ls /data/adb/magisk"'
# 4. Read back boot_a and verify byte-exact SHA-256 match
adb -s "$TARGET" shell 'su -c "dd if=/dev/block/by-name/boot_a bs=4M 2>/dev/null | sha256sum"'
# Expected: 639060ccec7f7419f665a66faf630059606ffb428199a765a64afba8f0fd0cd8
# 5. Confirm orange unlocked state and active slot
adb -s "$TARGET" shell getprop ro.boot.verifiedbootstate   # orange
adb -s "$TARGET" shell getprop ro.boot.slot_suffix          # _a
Post-Root Gotchas to Keep in Mind
Avoid adb reboot bootloader: Unlike adb reboot fastboot, it leaves bootonce-bootloader in the misc partition BCB, which can cause a later cold boot to park in fastboot. If you ever run it, follow docs/ROOT-PROCEDURE.md §8 to zero bytes 0..31 of /dev/block/by-name/misc block 0 while preserving bytes 32..4095.
Future OTA updates: An OTA will likely overwrite boot_a with stock (removing root until you extract and re-patch the new build's boot.img), though the AVB unlock itself is expected to survive.
Relocking: Never relock AVB while a Magisk-patched boot_a is flashed—restore your verified stock boot.img to boot_a first, otherwise verified boot will refuse to start.
Zygisk: Off by default; enable it inside the Magisk app if you need Zygisk modules.
Port of the tested 2026 jarvis2 unlock workflow
(`../onn-4k-pro-2026-unlock-root/`) to the onn. 4K Streaming Box (`YOC`,
fingerprint `onn/onn_4k_gtv/YOC`, serial prefix `GUSA`). Same method, same
rules: stop on failure, no automatic retry, one unlock write ever, no
automatic reboot.

## What is reused unchanged

- `native/unlock_logic.h` — byte-identical copy of the jarvis2 original
  (AVB TA `023f8f1a-292a-432b-8fc4-de8471358067`, command 2 read / command 3
  one-shot write state machine).
- `bin/armeabi-v7a/read_state` — the reviewed jarvis2 binary, hash identical
  to the upstream `NATIVE_SHA256.json`.
- `native/read_state.c`, `native/test_unlock_logic.c` — byte-identical copies.
- The whole `onn2026.unlock()` orchestration (identity checks, boot-id
  checks, exclusive attempt marker, push/hash-verify, one-shot marker
  consumption, outcome proof, independent readback, receipts) runs unmodified
  via `yoc_unlock.py`, which substitutes only the identity validation and
  `ROOT`/`PROFILE` pointers.

## What differs from the jarvis2 package

`native/unlock_once.c` differs from the jarvis2 original in exactly four
places: the header comment and the three hardware identity constants —
serial prefix `GUSA` (was `JUSA`), fingerprint prefix `onn/onn_4k_gtv/YOC:`
(was `onn/jarvis2/jarvis2:`), and `ro.product.device` check `YOC`
(was `jarvis2`). `yoc_unlock.py` additionally pins the exact fingerprint,
bootloader `01.01.260306.163417`, and slot `_a` in `profile.json`, and
validates `GUSA`-prefix serials the way the jarvis2 package validates
`JUSA`-prefix serials. The exact serial of the first unit is recorded only
in local `work/` receipts, which stay out of commits.

## Build and validation

```sh
# same documented command as tools/build_native.py in the jarvis2 repo
$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi28-clang \
  -std=c11 -D_GNU_SOURCE -O2 -Wall -Wextra -Werror -fPIE -pie \
  native/unlock_once.c -o bin/armeabi-v7a/unlock_once

# logic test (no host cc on this machine; ran as ARM binary on the YOC itself):
# "11 protocol scenarios passed; no failure retries a write." exit 0
```

Built and validated 2026-11-13 with NDK r28c (28.2.13676358). The host-side
logic test was executed on the target device because no host C compiler is
available; it is pure in-process logic (no TEE access, no writes).

## Evidence before the first write (read-only, 2026-11-13)

- `read_state` probe on this unit: TA session opened from shell (uid 2000,
  `LOGIN_PUBLIC`), command 2 returned `lock_state a=1` (locked), 0 writes.
  Binary removed after the run. Receipt: `work/20261113T000000Z-read-state-probe/`.
- `/dev/tee0` world-writable; OP-TEE reports AVB 1.2, virtual A/B enabled.
- Android baseline: `ro.boot.flash.locked=1`, `ro.boot.verifiedbootstate=green`,
  `ro.boot.vbmeta.device_state=locked`.

## Usage

```sh
python3 yoc_unlock.py --adb /tmp/opencode/platform-tools/adb \
  --target 10.0.0.44:5555 verify-files        # packaged inputs only
python3 yoc_unlock.py --adb /tmp/opencode/platform-tools/adb \
  --target 10.0.0.44:5555 unlock --accept-data-loss
python3 yoc_unlock.py --adb /tmp/opencode/platform-tools/adb \
  --target 10.0.0.44:5555 verify             # after the user's reboot
```

Unlock itself never reboots. The next reboot performs the Android factory
reset (data loss is accepted with `--accept-data-loss`); after setup, the
user re-enables ADB debugging and `verify` proves orange/unlocked.

## Rooting notes (next phase, not in this package yet)

- No `init_boot` partitions on the YOC: `boot_a`=`mmcblk0p20`,
  `boot_b`=`mmcblk0p21`, `vendor_boot_a`=`mmcblk0p5`,
  `vendor_boot_b`=`mmcblk0p6`; virtual A/B enabled, classic Amlogic layout.
- **Ramdisk partition confirmed (2026-11-13) from the validated stock
  images**: the generic ramdisk (`init`, GKI-style first-stage skeleton) is
  in `boot`; `vendor_boot` is vendor-only. The Magisk target is `boot_a`,
  not the Android 12-era `vendor_boot`.
- Stock images for the exact 15051976 build were sourced from Google's own
  full OTA for that build and validated byte-exactly against the two-manifest
  cross-check (`docs/FIRMWARE-SOURCES.md`; images in `cache/stock-15051976/`,
  out of git). Do not assume the 2024 repo's
  `firmware/stock-boot-15051976.img.gz` (jarvis/SNA) or the Android 12-era
  YOC OTA (XDA thread) matches this build.
- **Patched image built and verified (2026-11-13)**: Magisk v30.7 with its
  `armeabi-v7a` kit (the userland is 32-bit `zygote32` on this arm64-kernel
  box; the arm64 kit cannot exec there), run headlessly on-device via the
  APK's own `boot_patch.sh` because this ATV build has no file picker.
  Output: `cache/magisk-patched-15051976/new-boot.img` (out of git),
  receipt `work/20261113T040256Z-magisk-patch-50001366/`.
- **Flashed and verified (2026-11-13)**: the patched image was written to
  `boot_a` through recovery Fastbootd (bootloader fastboot refuses writes
  on this unit as a "locked device"; the recovery-userspace Fastbootd
  accepts them while unlocked-orange) and booted cleanly on the same
  build. A headless patch+flash skips Magisk's normal install step, so the
  first boot lacked `/data/adb/magisk`; that gap was repaired through the
  app's own sanctioned EnvFix flow (app binaries copied into
  `/data/adb/magisk`, no partition writes), after which `su` is
  magic-mounted at `/system_ext/bin/su`.
- **Granting shell superuser on this build**: the Magisk prompt
  (`SuRequestActivity`) is invisible to uiautomator on Android 14
  (`suTapjack` attaches an empty accessibility delegate, and the toggle is
  removed from Settings on SDK ≥ 32), and its 10 s countdown auto-denies
  and *persists* the deny policy forever by default. Working procedure:
  revoke any `[SharedUID] Shell` deny row in the app's Superuser tab, fire
  the `su` request with the app foreground, then drive the prompt through
  the input channel — `keyevent 22` (DPAD right, deny→grant focus) and
  `keyevent 23` (DPAD center, click grant) about 3.5 s after firing.
  Verified: `su -c id` → `uid=0(root)`, policy
  `uid=2000|policy=2|until=0`, and a `boot_a` readback whose sha256 equals
  the flashed image. Receipt:
  `work/20261113T041934Z-flash-boot-3a68a3/`.
  **Full step-by-step (sanitized, self-contained):
  `docs/ROOT-PROCEDURE.md`.**
- The reset-button fastboot menu documented on XDA for this model is a
  hardware fallback if a future flash is unbootable.
- This is the first YOC on this method; `unlock_hardware_verified` in
  `profile.json` flips to true only after the first verified unlock.


---

## Experimental One-Click Linux Wizard (`UNTESTED`)

> [!WARNING]
> **UNTESTED WRAPPER:** An experimental, self-contained Linux GUI/CLI wizard wrapping Phases 1–8 lives in [`oneclick-untested/`](oneclick-untested/README.md). While it calls this repository's verified binaries (`bin/armeabi-v7a/read_state`, `bin/armeabi-v7a/unlock_once`) and OTA/boot tools (`tools/*.py`), **the automated wrapper itself has NOT yet been tested end-to-end on live hardware.** Use the manual step-by-step instructions above for the proven flow, or inspect [`oneclick-untested/README.md`](oneclick-untested/README.md) before running.
