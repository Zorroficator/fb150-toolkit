# Flashing the FB150 over USB

> **Warning:** These steps change the dongle's flash. A mistake can leave the
> dongle stuck in the bootloader or, in the worst case, make it unusable. Only
> use your own device, at your own risk. The cycle was run once on one dongle
> (app 2.5, bootloader 0.8). Other firmware versions may behave differently.
> The hardened versions of the device-changing scripts have not yet been run on
> the device. They ask you to type a word before `destroy.py` (`DESTROY`),
> `erase.py` (`ERASE`) and `enable.py` (`ENABLE`), and before `reboot.py`
> (`REBOOT`, only when the validity word is invalid). `write_restore.py` does not
> ask; it refuses a flash that is not blank. `erase.py` and `enable.py`
> additionally read the whole application area and compare it with a file first.

The full cycle **DESTROY, ERASE, WRITE, ENABLE, REBOOT** was carried out over
USB, without opening the case. In the end the original Fitbit firmware ran again
and gave byte-identical answers to those before the cycle. The only image ever
written was the device's own backup. No custom firmware has been built or
tested (see "Outlook" below).

Protocol details: [protocol.md](protocol.md).

## Safety rules

1. **Back up first.** Right after DESTROY, read the application area and the
   bootloader area twice and compare (`boot_dump.py`). There is no way to read
   the flash before DESTROY, because the application refuses READ_FLASH.
2. **WRITE only to `0x2000-0x1E7FF`.** The bootloader does not check addresses.
   A write below `0x2000` could clear bits in the bootloader itself.
   `write_restore.py` checks the range for every packet and stops if one is outside.
3. **Validity word last.** `write_restore.py` keeps `0x2090-0x2093` at
   `FF FF FF FF` (invalid) while writing. ENABLE makes it valid, and
   `enable.py` sends it only after it has read the whole area
   `0x2000-0x1E7FF` back and found it byte-identical to the image file (with
   that one word expected as `FF FF FF FF` on the device and `00 00 00 00` in
   the file). Any other difference aborts and ENABLE is not sent. If writing is
   interrupted, the bootloader stays active and the cycle can be repeated. A
   half-written image is never enabled by the script.
4. **Check the mode before every step.** In bootloader mode `02 FD` answers with
   version 0.8. In application mode `02 01` answers with the version and `02 FD`
   gives NAK `0x3002`. `erase.py`, `write_restore.py`, `enable.py`,
   `reboot.py` and `boot_dump.py` abort when they do not see bootloader 0.8,
   and `destroy.py` aborts when app 2.5 does not answer `02 01`. Every script
   also stops if more than 64 old reports are pending, or if it does not find
   exactly one control interface.
5. **One kind of device-changing command per script run.** Each script sends only
   one kind of device-changing command (`write_restore.py` sends many WRITE packets)
   and otherwise only reads. Run them one by one and check the output
   before the next step.
6. Close Fitbit Connect or any other program that uses the dongle.
7. **Run `destroy.py` only if you can finish the whole cycle.** After DESTROY the
   dongle leaves the bootloader only through ERASE, WRITE, ENABLE and REBOOT.
   `destroy.py` checks that exactly one dongle with app 2.5 is connected and
   waits for you to type `DESTROY`. The ENABLE code is in `enable.py` and
   documented in [protocol.md](protocol.md); the cycle has to work on your
   device, and `destroy.py` cannot check that for you.

## Prerequisites

- Python 3 with [hidapi](https://pypi.org/project/hidapi/), preferably in a venv:
  `python3 -m venv .venv && .venv/bin/pip install hidapi`
- Tested on macOS. Linux: not supported yet. On one Linux system an earlier
  version of these scripts did not find the control interface (the usage page
  did not match or was not reported) and stopped without sending anything. A
  udev rule for `2687:fb01` is probably needed as well.

## Steps as carried out

The results were observed with the earlier versions of the scripts. The
commands shown are the current ones; the hardened versions add the checks
described in "Script notes".

| # | Script | Command | Observed result |
|---|---|---|---|
| 0 | `query.py` | `02 01` | app 2.5; note the reply as reference |
| 1 | `destroy.py` | DESTROY_IMAGE | read error (restart), then the same USB ID shows up again; `02 FD` gives bootloader 0.8 |
| 2 | `boot_dump.py backup` and `boot_dump.py backup_bl 0 1FFF` | READ_FLASH | both dumps read twice with identical hashes. Application starts with a long jump at `0x2000`. Validity word `0x2090` = `00 00 00 00` |
| 3 | `erase.py --backup backup/fb150_flash_02000-1E7FF.bin` | ERASE | ACK; read-back of `0x2000-0x1E7FF` is all `FF`; bootloader unchanged |
| 4 | `write_restore.py backup/fb150_flash_02000-1E7FF.bin --image-out backup/target_image.bin` | WRITE x 4,828 | every packet ACKed, 36 all-`FF` packets skipped. Read-back = target image (backup with `0x2090-0x2093` = `FF FF FF FF`) |
| 5 | `enable.py --image backup/fb150_flash_02000-1E7FF.bin` | ENABLE_FIRMWARE | ACK; no restart by itself; `02 01` gives NAK, `02 FD` gives 0.8. Read-back: `0x2090` = `FF FF 00 00`, otherwise identical |
| 6 | `reboot.py` | REBOOT | ACK, restart; `02 01` gives app 2.5 and `02 FD` gives NAK `0x3002`, byte-identical to step 0 |

Read-backs (steps 3-5) use `boot_dump.py` with a new output directory each
time. The script refuses to overwrite an existing file.

## Script notes

- `write_restore.py <dump.bin>` takes the backup file as a required argument. The
  file must be exactly 116,736 bytes (`0x2000-0x1E7FF`) and come from a dump
  taken right after DESTROY: it stops before touching the device unless
  `0x2090-0x2093` is `00 00 00 00`, and it sets that word to `FF FF FF FF`.
- `write_restore.py --image-out <path>` additionally saves this target image for
  the later read-back comparison. It never overwrites an existing file. There is no
  fixed temporary path any more.
- Dump files (`boot_dump.py`, and the target image of `write_restore.py
  --image-out`) are created as new files, readable only by you (mode 0600). An
  existing file is never overwritten.
- `boot_dump.py` checks the range (start and end+1 divisible by 4, start <= end
  <= `0x1FFFF`) before it sends anything.
- `write_restore.py` first reads `0x2000-0x1E7FF` and refuses to write unless
  the area is blank (all `FF`); run `erase.py` first.
- `erase.py --backup <dump.bin>` needs the same backup file (116,736 bytes,
  validity word `00 00 00 00`). It reads the whole area from the device and
  requires one of two states: it equals the file (or the file with the validity
  word `FF FF FF FF`, which is the state after `write_restore.py`), reported as
  "verified: equals backup"; or it is an interrupted `write_restore.py`, where
  every byte equals the byte that would have been written or is still `FF`,
  reported as "partially written" with the number of written and unwritten
  bytes. Power loss or unplugging during `write_restore.py` can also leave a
  half-programmed byte (flash programming only turns bits from 1 to 0, so such
  a byte lies between `FF` and its target value: every bit that is 1 in the
  backup byte is still 1). `erase.py` tolerates up to 4 of these, reports their
  number and the first address, and ERASE resets them. Use only the backup taken
  from this very dongle: where the backup byte is `00`, every device byte passes
  this test, so with a foreign backup (other dongle or firmware state) up to 4
  device bytes that are not in the backup may be lost by ERASE. More than 4, or any other
  deviating byte (including a non-`FF` validity word), aborts. There is no
  override. `enable.py` and `write_restore.py` stay strict and refuse such a flash. A blank area
  (all `FF`) needs no ERASE: the script says so and exits with status 0 without
  sending anything. You must type `ERASE`. A NAK or no reply gives a non-zero exit
  status, and afterwards the area is read again and must be all `FF`.
- `enable.py --image <dump.bin>` takes the same backup file. It reads the whole
  area back and requires it to equal the file, except that `0x2090-0x2093` must
  still be `FF FF FF FF` on the device (the file holds `00 00 00 00`). Only
  then, and after you type `ENABLE`, it sends the frame. It requires the ACK,
  waits 10 s, reads the validity word back and reports whether it is valid. The
  exit status is non-zero if any of this fails.
- `reboot.py` requires bootloader 0.8 and reads the validity word at `0x2090`.
  If it is valid, it reboots without a prompt. If it is not valid, the dongle
  would come back in the bootloader, and you must type `REBOOT`.
- The scripts import `fb150_hid.py` from the same folder; keep the `scripts/`
  files together.
- ENABLE right after DESTROY (without ERASE/WRITE) has no effect, because flash
  bits cannot be set back to 1 without an erase. Observed: the dongle stayed in
  the bootloader after ENABLE + REBOOT.

## Recovery

- Stuck in the bootloader: the dongle still answers `02 FD`. Repeat ERASE,
  WRITE, ENABLE, REBOOT with the backup.
- Bootloader damaged: USB recovery is then probably no longer possible. The CC2540 debug
  interface (DD/DC test pads on the board) was not locked on the tested
  device. A CC Debugger would then be the last resort, which means opening the
  case (assumed, not tried).

## Outlook (not done)

- Ready-made TI firmware for the CC2540 (packet sniffer, HCI) is built for
  address 0 with its own USB stack. For this bootloader an image would have to
  be linked at `0x2000` and follow the bootloader's interrupt forwarding
  (assumed).
- Open USB code for SDCC exists for related chips (for example the Pololu Wixel
  SDK for the CC2511), but nothing for the CC2540 radio without TI's stack.
- If you build your own firmware, do not distribute it with a test USB ID such
  as `1209:0001`; that ID is for private testing only.
