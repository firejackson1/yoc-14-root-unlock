# onn. 4K Streaming Box (`YOC`) — Android 14 Unlock & Magisk Root

Unlock the bootloader (direct OP-TEE AVB unlock) and install Magisk v30.7 root on the **Walmart onn. 4K Streaming Box (`YOC`)** running Android 14 (`URO4.260304.011.B1` / build `15051976`).

* **No `fastboot flashing unlock` needed** (closed by firmware since Android 12 build `11261715`)
* **No reset-button recovery menu, no OTG cable, and no opening the box**
* **Strict safety guards:** stops immediately on any device/build mismatch, performs one unlock write ever, never auto-retries, never auto-reboots, and records full receipts locally in `work/`

---

## Table of Contents

1. [Before You Start (Compatibility & Warnings)](#before-you-start-compatibility--warnings)
2. [What You Need](#what-you-need)
3. [Step-by-Step Guide](#step-by-step-guide)
   * [Phase 1: Prepare the Box and Linux Host](#phase-1-prepare-the-box-and-linux-host)
   * [Phase 2: Unlock AVB (Direct Trusted-Service Unlock)](#phase-2-unlock-avb-direct-trusted-service-unlock)
   * [Phase 3: Download & Verify Exact Stock `boot.img`](#phase-3-download--verify-exact-stock-bootimg)
   * [Phase 4: Patch `boot.img` On-Device with Magisk v30.7](#phase-4-patch-bootimg-on-device-with-magisk-v307)
   * [Phase 5: Flash `boot_a` via Recovery Fastbootd](#phase-5-flash-boot_a-via-recovery-fastbootd)
   * [Phase 6: First-Boot Magisk Environment Fix](#phase-6-first-boot-magisk-environment-fix)
   * [Phase 7: Grant Shell Superuser (`su`)](#phase-7-grant-shell-superuser-su)
   * [Phase 8: Final Verification](#phase-8-final-verification)
4. [Post-Root Gotchas](#post-root-gotchas)
5. [Experimental One-Click Linux Wizard (`UNTESTED`)](#experimental-one-click-linux-wizard-untested)
6. [Technical Notes & Provenance](#technical-notes--provenance)

---

## Before You Start (Compatibility & Warnings)

> [!CAUTION]
> **Data Wipe & Brick Risk:**
> * **Factory Reset:** Unlocking triggers an automatic **factory reset** on the next reboot, erasing all apps, accounts, and settings. Back up anything important first.
> * **Exact Build Only:** Never flash a `boot.img` whose size or SHA-256 hash does not match the exact values below, and do **not** use images from the onn. 4K Pro (`jarvis`/`jarvis2`) or older Android 12 guides (`vendor_boot` is **not** the Magisk target on Android 14).

Your box **must** match every value in this table (`yoc_unlock.py` enforces all of them before writing):

| Check | Required Value |
| :--- | :--- |
| **Model** | Walmart **onn. 4K Streaming Box** (not the 4K Pro or HD Stick) |
| **Device Codename** (`ro.product.device`) | `YOC` |
| **Serial Prefix** (`ro.serialno`) | Starts with `GUSA` |
| **Android Build** | Android 14 — `URO4.260304.011.B1` (`15051976`) |
| **Fingerprint** (`ro.build.fingerprint`) | `onn/onn_4k_gtv/YOC:14/URO4.260304.011.B1/15051976:user/release-keys` |
| **Bootloader** (`ro.bootloader`) | `01.01.260306.163417` |
| **Active Slot** (`ro.boot.slot_suffix`) | `_a` |

---

## What You Need

* A **Linux PC** (Debian/Ubuntu recommended) with `python3`, `git`, `adb`, and `fastboot` (`platform-tools`).
* Your **onn. 4K (`YOC`)** hooked up to a TV with its remote and steady power.
* A **USB data cable** connecting the YOC to your Linux PC (required in Phase 5 for `fastbootd`; Phases 1–4 work over either USB or Wi-Fi ADB).
* The official **Magisk v30.7 APK** (`Magisk-v30.7.apk`) from [topjohnwu/Magisk releases](https://github.com/topjohnwu/Magisk/releases/tag/v30.7).

---

## Step-by-Step Guide

### Phase 1: Prepare the Box and Linux Host

1. **Enable USB Debugging on your TV:**
   * Go to **Settings → System → About**.
   * Scroll down to **Android TV OS build** and click it **7 times** until *Developer options* are enabled.
   * Go to **Settings → System → Developer options** and turn on **USB debugging**.
   * *(If connecting over Wi-Fi first)* Note the box's IP address under **Settings → Network & Internet**.

2. **Clone both required repositories side-by-side on your Linux PC:**

   > [!IMPORTANT]
   > `yoc_unlock.py` imports `onn2026.py` from `../onn-4k-pro-2026-unlock-root`, so **both** folders must sit inside the same parent directory.

   ```bash
   mkdir -p ~/yoc-root && cd ~/yoc-root
   git clone https://github.com/openensemble/onn-4k-pro-2026-unlock-root.git
   git clone https://github.com/firejackson1/yoc-14-root-unlock.git
   cd yoc-14-root-unlock
   ```

3. **Connect ADB and approve the prompt on your TV:**

   ```bash
   # Skip `adb connect` if already plugged in via USB:
   adb connect <BOX_IP>:5555

   adb devices
   ```

   Look at your TV and select **Allow** on the *"Allow USB debugging?"* dialog.

4. **Set shell variables and confirm your device matches the exact supported profile:**

   ```bash
   ADB="$(which adb)"
   TARGET="<BOX_IP>:5555"   # or your USB serial shown in `adb devices`

   adb -s "$TARGET" shell getprop ro.product.device
   adb -s "$TARGET" shell getprop ro.serialno
   adb -s "$TARGET" shell getprop ro.build.fingerprint
   adb -s "$TARGET" shell getprop ro.bootloader
   adb -s "$TARGET" shell getprop ro.boot.slot_suffix
   ```

   Verify the output matches `YOC`, `GUSA...`, `onn/onn_4k_gtv/YOC:14/URO4.260304.011.B1/15051976:user/release-keys`, `01.01.260306.163417`, and `_a`. **Stop here if any value differs.**

---

### Phase 2: Unlock AVB (Direct Trusted-Service Unlock)

This flips the OP-TEE AVB lock state from `1` (locked) to `0` (unlocked) directly from a plain ADB shell.

1. **Verify the packaged binaries offline:**

   ```bash
   python3 yoc_unlock.py --adb "$ADB" --target "$TARGET" verify-files
   ```

   Confirm it prints `"packaged_inputs_verified": true`.

2. **Run the single-shot AVB unlock write:**

   ```bash
   python3 yoc_unlock.py --adb "$ADB" --target "$TARGET" unlock --accept-data-loss
   ```

   * Performs **one** write, verifies the readback (`state=0`), removes the temporary binary, saves receipts in `work/`, and **does not reboot**.
   * If it prints `STOP:` or fails, **do not rerun it**—check the receipt JSON inside `work/` first.

3. **Reboot manually and complete the factory reset:**
   * Reboot the box (`adb -s "$TARGET" reboot` or unplug/replug power).
   * Confirm the factory data wipe on the TV if Android Recovery prompts you.
   * Complete first-time Android TV setup, connect to Wi-Fi/Ethernet, and **re-enable Developer options → USB debugging**.
   * Reconnect ADB (`adb connect <BOX_IP>:5555` if over Wi-Fi) and approve the TV debugging prompt again.

4. **Verify that the unlock persisted after reboot:**

   ```bash
   python3 yoc_unlock.py --adb "$ADB" --target "$TARGET" verify
   ```

   Confirm the output shows `"unlocked_on_current_boot": true`, `"secure_lock_state": 0`, `ro.boot.verifiedbootstate=orange`, `ro.boot.flash.locked=0`, and `ro.boot.vbmeta.device_state=unlocked`.

---

### Phase 3: Download & Verify Exact Stock `boot.img`

Instead of downloading an 885 MB OTA zip, `tools/fetch_full_ota_partitions.py` pulls only `boot.img` from Google's signed full OTA using HTTP range requests and verifies every block and SHA-256 digest.

1. **Create the expected-hash validation file** (from [`docs/FIRMWARE-SOURCES.md`](docs/FIRMWARE-SOURCES.md)):

   ```bash
   cat > expected-15051976.json <<'EOF'
   {
     "boot": {
       "size": 67108864,
       "sha256": "9573ad1de84af6bef755b6ff355983831e5864e3c40fdc4901d5ccfabcc4d092"
     }
   }
   EOF
   ```

2. **Extract `boot.img` from Google's full OTA for build `15051976`:**

   ```bash
   python3 tools/fetch_full_ota_partitions.py \
     --url "https://android.googleapis.com/packages/ota-api/package/f504b3fd7088e606bc8eaba9542a03709b474d62.zip" \
     --expected expected-15051976.json \
     --images-dir cache/stock-15051976 \
     --receipt-dir work/stock-fetch \
     boot
   ```

3. **Inspect and confirm the stock image:**

   ```bash
   python3 tools/inspect_boot_image.py cache/stock-15051976/boot.img
   sha256sum cache/stock-15051976/boot.img
   ```

   Confirm all three:
   * **Size:** `67108864` bytes (64 MiB)
   * **SHA-256:** `9573ad1de84af6bef755b6ff355983831e5864e3c40fdc4901d5ccfabcc4d092`
   * **`has_init`:** `true` (proves the generic ramdisk is in `boot`)

   Keep `cache/stock-15051976/boot.img` safe as your stock rollback image.

---

### Phase 4: Patch `boot.img` On-Device with Magisk v30.7

This Android TV build has no file picker (`DocumentsUI`), so we run Magisk's `boot_patch.sh` headlessly over ADB. Because the YOC runs a **32-bit userland** (`armeabi-v7a`, `zygote32`, no `linker64`) on an arm64 kernel, you **must** stage the `armeabi-v7a` binaries from the APK.

1. **Place `Magisk-v30.7.apk` in `yoc-14-root-unlock/` and install it on the box:**

   ```bash
   sha256sum Magisk-v30.7.apk
   # Expected: e0d32d2123532860f97123d927b1bb86c4e08e6fd8a48bfc6b5bee0afae9ebd5

   adb -s "$TARGET" install Magisk-v30.7.apk
   ```

2. **Extract the `armeabi-v7a` kit + scripts and push them with `boot.img` to the box:**

   ```bash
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
   ```

3. **Run `boot_patch.sh` on the device:**

   ```bash
   adb -s "$TARGET" shell 'cd /data/local/tmp/magisk-patch && KEEPVERITY=true KEEPFORCEENCRYPT=true PATCHVBMETAFLAG=false RECOVERYMODE=false LEGACYSAR=false sh boot_patch.sh boot.img'
   ```

   > [!NOTE]
   > Seeing **three `Failed to patch` lines is completely normal**—those are Samsung kernel hexpatches (`RKP` / `defex` / `PROCA`) that don't exist on an Amlogic kernel. Confirm `Stock boot image detected` appears and the command exits `0`.

4. **Pull `new-boot.img` back to your PC and verify its deterministic SHA-256:**

   ```bash
   mkdir -p cache/magisk-patched-15051976
   adb -s "$TARGET" pull /data/local/tmp/magisk-patch/new-boot.img cache/magisk-patched-15051976/new-boot.img
   adb -s "$TARGET" shell "rm -rf /data/local/tmp/magisk-patch"

   ls -l cache/magisk-patched-15051976/new-boot.img
   sha256sum cache/magisk-patched-15051976/new-boot.img
   ```

   **Stop if either value does not match:**
   * **Size:** `67108864` bytes
   * **SHA-256:** `639060ccec7f7419f665a66faf630059606ffb428199a765a64afba8f0fd0cd8`

---

### Phase 5: Flash `boot_a` via Recovery Fastbootd

> [!WARNING]
> Use **userspace `fastbootd`** (`adb reboot fastboot`), **NOT** bootloader fastboot (`adb reboot bootloader`). Bootloader fastboot has a separate gate that stays locked (`unlocked: no`), refuses writes, and leaves a `bootonce-bootloader` flag in `misc`.

1. **Install Linux USB `udev` rules** so `fastboot` can access the device without root:

   ```bash
   sudo tee /etc/udev/rules.d/51-onn-fastboot.rules <<'EOF'
   SUBSYSTEM=="usb", ATTRS{idVendor}=="18d1", ATTRS{idProduct}=="4ee0", MODE="0666"
   SUBSYSTEM=="usb", ATTRS{idVendor}=="18d1", ATTRS{idProduct}=="4ee7", MODE="0666"
   EOF
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ```

2. **Connect the YOC to your Linux PC with a USB data cable and reboot into Fastbootd:**

   ```bash
   adb -s "$TARGET" reboot fastboot
   ```

   Wait ~15–30 seconds for the box to enter Recovery Fastbootd over USB.

3. **Confirm Fastbootd + slot `a`, flash `boot_a`, and reboot:**

   ```bash
   fastboot devices
   fastboot getvar is-userspace     # MUST print: yes
   fastboot getvar current-slot     # MUST print: a
   fastboot flash boot_a cache/magisk-patched-15051976/new-boot.img
   fastboot reboot
   ```

---

### Phase 6: First-Boot Magisk Environment Fix

Because patching headlessly skips Magisk's normal app-driven install step, `/data/adb/magisk` is empty on the first boot and `su` is not mounted yet.

1. Wait for Android TV to finish booting.
2. On your TV, go to **Settings → Apps → See all apps → Magisk → Open** *(Magisk may not appear on the Google TV home launcher)*. If it was already open, force-stop and reopen it.
3. When **"Requires additional setup — proceed and reboot?"** appears, click **OK**.
   * Magisk copies its v30.7 `armeabi-v7a` binaries into `/data/adb/magisk` (no partition writes) and reboots automatically.
4. Wait for Android TV to finish rebooting and reconnect ADB.

---

### Phase 7: Grant Shell Superuser (`su`)

Two Android 14 quirks apply to Magisk's superuser prompt (`SuRequestActivity`):
* Its **10-second countdown auto-denies and permanently saves the Deny policy** if left unanswered.
* Tapjacking protection (`suTapjack`) hides the prompt from `uiautomator`.

1. **Clear any saved Deny policy (if `su` was already attempted):**
   * On the TV, open **Magisk → Superuser** tab.
   * If **`[SharedUID] Shell`** is listed, open it → **Revoke** → confirm.

2. **Keep Magisk open in the foreground on your TV and request `su`:**

   ```bash
   adb -s "$TARGET" shell su -c id
   ```

3. **Grant the prompt ~3.5 seconds later** *(after the first countdown tick enables the Grant button)*:
   * **With your TV remote:** Press **Right** (moves focus from *Deny* → *Grant*), then **Select/OK**.
   * **Or from a second terminal on your Linux PC:**

     ```bash
     adb -s "$TARGET" shell input keyevent 22   # DPAD_RIGHT (Deny -> Grant)
     adb -s "$TARGET" shell input keyevent 23   # DPAD_CENTER (Click Grant)
     ```

---

### Phase 8: Final Verification

Run all five checks to confirm persistent root and a byte-exact `boot_a` partition:

```bash
# 1. Confirm root shell
adb -s "$TARGET" shell su -c id
# Expected: uid=0(root) gid=0(root) groups=0(root) context=u:r:magisk:s0

# 2. Confirm permanent Allow policy for shell (uid 2000)
adb -s "$TARGET" shell 'su -c "magisk --sqlite \"select * from policies\""'
# Expected: uid=2000|policy=2|until=0|logging=1|notification=1

# 3. Confirm Magisk environment files in /data/adb/magisk
adb -s "$TARGET" shell 'su -c "ls /data/adb/magisk"'

# 4. Read back boot_a and confirm byte-exact SHA-256 match
adb -s "$TARGET" shell 'su -c "dd if=/dev/block/by-name/boot_a bs=4M 2>/dev/null | sha256sum"'
# Expected: 639060ccec7f7419f665a66faf630059606ffb428199a765a64afba8f0fd0cd8

# 5. Confirm orange verified boot state and active slot
adb -s "$TARGET" shell getprop ro.boot.verifiedbootstate   # orange
adb -s "$TARGET" shell getprop ro.boot.slot_suffix          # _a
```

---

## Post-Root Gotchas

* **Avoid `adb reboot bootloader`:** Unlike `adb reboot fastboot`, `adb reboot bootloader` writes `bootonce-bootloader` into the `misc` partition BCB, which can park a later unattended cold boot in fastboot. If you ever run it, clear bytes `0..31` of `/dev/block/by-name/misc` block 0 as documented in [`docs/ROOT-PROCEDURE.md` §8](docs/ROOT-PROCEDURE.md#8-bcb-hygiene-after-adb-reboot-bootloader).
* **Future OTA updates:** Installing a system OTA will likely restore stock `boot_a` (requiring you to extract and re-patch the new build's `boot.img`), though the OP-TEE AVB unlock itself is expected to survive.
* **Relocking:** Never relock AVB while a patched `boot_a` is installed—flash your verified stock `boot.img` back to `boot_a` first, otherwise verified boot will refuse to boot.
* **Zygisk:** Disabled by default; enable it in Magisk settings if you want Zygisk modules.

---

## Experimental One-Click Linux Wizard (`UNTESTED`)

> [!WARNING]
> **UNTESTED WRAPPER:** An experimental, self-contained Linux desktop GUI (`tkinter`) and terminal CLI (`--cli`) wizard automating Phases 1–8 lives in [`oneclick-untested/`](oneclick-untested/README.md). While it invokes this repository's verified binaries (`bin/armeabi-v7a/read_state`, `bin/armeabi-v7a/unlock_once`) and OTA/boot scripts (`tools/*.py`), **the automated wrapper itself has NOT yet been tested end-to-end on live hardware.** Follow the manual guide above for the hardware-proven procedure, or read [`oneclick-untested/README.md`](oneclick-untested/README.md) before testing.

```bash
cd oneclick-untested
./install-linux.sh   # installs adb/fastboot/python3-tk, USB udev rules, and Desktop launcher
./run.sh             # launches GUI (or `./run.sh --cli` for terminal mode)
```

---

## Technical Notes & Provenance

Port of the tested 2026 `jarvis2` unlock workflow (`openensemble/onn-4k-pro-2026-unlock-root`) to the onn. 4K Streaming Box (`YOC`, fingerprint `onn/onn_4k_gtv/YOC`, serial prefix `GUSA`). Same method, same rules: stop on failure, no automatic retry, one unlock write ever, no automatic reboot.

### Documentation Index

* [`docs/ROOT-PROCEDURE.md`](docs/ROOT-PROCEDURE.md) — Concise technical root reference & BCB hygiene notes
* [`docs/FIRMWARE-SOURCES.md`](docs/FIRMWARE-SOURCES.md) — OTA lineage, cross-manifest SHA-256 validation table for build `15051976`, and ramdisk analysis
* [`docs/RESULTS.md`](docs/RESULTS.md) — Measured execution traces, bootloader/fastboot gate survey, and prior art

### What Is Reused Unchanged from `jarvis2`

* `native/unlock_logic.h` — byte-identical copy of the `jarvis2` original (OP-TEE AVB TA `023f8f1a-292a-432b-8fc4-de8471358067`, command `2` read / command `3` one-shot write state machine).
* `bin/armeabi-v7a/read_state` — reviewed `jarvis2` binary, SHA-256 identical to upstream `NATIVE_SHA256.json`.
* `native/read_state.c`, `native/test_unlock_logic.c` — byte-identical copies.
* `onn2026.unlock()` orchestration (identity checks, `boot_id` checks, exclusive attempt marker, push/hash-verify, one-shot marker consumption, outcome proof, independent readback, receipts) runs unmodified via `yoc_unlock.py`.

### What Differs from `jarvis2`

`native/unlock_once.c` differs in four places only: the header comment and the three hardware identity constants — serial prefix `GUSA` (was `JUSA`), fingerprint prefix `onn/onn_4k_gtv/YOC:` (was `onn/jarvis2/jarvis2:`), and `ro.product.device` check `YOC` (was `jarvis2`). `yoc_unlock.py` pins the exact fingerprint, bootloader `01.01.260306.163417`, and slot `_a` in `profile.json`.

### Native Build & Validation

Built and validated with Android NDK r28c (`28.2.13676358`):

```sh
$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi28-clang \
  -std=c11 -D_GNU_SOURCE -O2 -Wall -Wextra -Werror -fPIE -pie \
  native/unlock_once.c -o bin/armeabi-v7a/unlock_once

# Pure in-process protocol test (11 scenarios passed; no failure retries a write; exit 0)
```
