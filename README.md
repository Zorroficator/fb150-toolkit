<img src="docs/banner.svg" alt="fb150-toolkit banner" width="100%">

> [!WARNING]
> **These scripts write to the dongle's flash memory.** Wrong use can leave the
> dongle permanently unusable. Use them only on a device you own. No warranty of
> any kind, see [LICENSE](LICENSE). This project is not affiliated with Fitbit or
> Google. It was tested on macOS; on Linux only the read-only `query.py` and
> `rx_sweep.py` were run. The hardened versions of all five
> device-changing scripts (`destroy.py`, `erase.py`, `write_restore.py`,
> `enable.py`, `reboot.py`) have not yet been tried on the device. The full cycle
> was completed with earlier versions of these scripts; afterwards the dongle
> answered byte-identically to before. `rx_sweep.py` and `rx_rssi_test.py` are
> English ports of scripts that ran on the device; the ported versions themselves
> have not been run on the device yet.

# fb150-toolkit

[Deutsch](README_DE.md) | English

## Motivation

The FB150 was a USB accessory for syncing old Fitbit trackers with a computer.
The FCC grant for the model (XRAFB150) is dated 6 November 2012, so the design is
about 14 years old; the tested unit carries a CMIIT approval ID from 2014.
Fitbit has since retired the computer sync that the dongle was made for:
on 13 October 2022 it removed the option to sync a device through the Fitbit
Connect app on a computer and pointed users to the phone app
([Android Police](https://www.androidpolice.com/fitbit-disconnect-connect-app-october/),
[Thurrott](https://www.thurrott.com/wearables/fitbit/270755/fitbit-is-killing-desktop-sync); both quote
Fitbit's support article, whose old address now redirects to an unrelated page). Whether
any current software still uses the dongle was not checked; recent Fitbit
devices sync through the phone app.

Instead of throwing it away, this project gives the dongle a new purpose. It
contains a TI CC2540 (8051 core and 2.4 GHz BLE radio). It can be reflashed over
USB alone, without opening the case and without a debugger. So far this gives a
verified backup-and-restore cycle over USB and a simple 2.4 GHz channel scanner
that runs on the stock firmware. Custom firmware has not been tried yet.

## Overview

Back up and restore the firmware of the Fitbit FB150 wireless sync dongle over USB,
without opening the case, and use its stock firmware as a 40-channel 2.4 GHz
receive-level scanner.

The FB150 is the small USB Bluetooth LE dongle that came with older Fitbit
trackers. Inside is a **TI CC2540F128** (8051 core, 128 KB flash, BLE radio,
USB). This repository documents what its USB interface can do. It contains
Python scripts for the dongle's USB bootloader and for its radio test commands.

- **Flashing:** the full cycle DESTROY, ERASE, WRITE, ENABLE, REBOOT was carried
  out over USB on one dongle. Afterwards the original firmware ran again and
  answered byte-identically to before.
- **Channel scanner:** the stock firmware has a Bluetooth Direct Test Mode
  (DTM) receiver test. Together with READ_RSSI it gives a raw receive level per
  channel for channels 0-39 (2402-2480 MHz by DTM convention, see Known limits). No flashing is
  needed and nothing is transmitted.

This repository contains **no** Fitbit firmware, no Fitbit software and no
firmware dumps. It does contain two constants needed to restore the dongle (see
Legal). Statements are marked as **verified** (observed on the device,
or checked directly in code) or **assumed** (plausible, not proven).

## Warnings

- **At your own risk.** Flashing can leave the dongle stuck in the bootloader
  or make it unusable. No warranty of any kind (see [LICENSE](LICENSE)).
- **Only use devices you own.**
- Everything was tested on **one** dongle (app firmware 2.5, bootloader 0.8)
  on macOS (on Linux only `query.py` and `rx_sweep.py`). Other versions may
  behave differently.
- `destroy.py`, `erase.py`, `write_restore.py`, `enable.py` and `reboot.py`
  **change the device**. Read [docs/flashing.md](docs/flashing.md) before using
  them. `destroy.py`, `erase.py` and `enable.py` ask you to type a word first;
  `reboot.py` asks only if the validity word is invalid. `write_restore.py` does
  not ask: it starts writing as soon as the flash is blank. `erase.py` and
  `enable.py` first compare the whole flash with your backup file. Use only the
  backup taken from this very dongle: with a foreign backup, `erase.py` may
  accept up to 4 bytes that differ from it, and ERASE then destroys their
  original values. Details: [docs/flashing.md](docs/flashing.md).
- **Never send the transmitter test command (`0x0A`).** It makes the dongle
  transmit until a matching TEST_END command arrives or the dongle is unplugged;
  the firmware has no time limit (static analysis, never run on the device). If a
  script crashes during the test, the dongle keeps transmitting. It can also send
  a constant, unmodulated carrier, which can interfere with other 2.4 GHz devices
  nearby. None of the scripts in this repository send this command; they only use
  the receiver test (`0x0B`).

## Hardware

| Item | Value |
|---|---|
| Device | Fitbit Wireless Sync Dongle FB150 (FCC ID XRAFB150) |
| Chip | TI CC2540F128 (USB version reply consistent with the 128 KB variant; chip identified on a published teardown photo of the same dongle model, the tested unit was not opened) |
| USB | `2687:fb01`, "Fitbit Base Station", Full Speed, HID |
| Firmware tested | app 2.5, bootloader 0.8 |

## Requirements

- Python 3
- [hidapi](https://pypi.org/project/hidapi/) (`pip install hidapi`, preferably in a venv)
- Fitbit Connect or any other program using the dongle must not be running.
- Linux: the read-only scripts work. `query.py` and `rx_sweep.py` were run on a
  Raspberry Pi 5 (Debian 13, kernel 6.18, hidapi 0.15.0 from pip). The flashing
  scripts have not been run on Linux. hidapi's Linux libusb backend reports
  usage page 0 for every interface, which is why an earlier version found no
  control interface. When no interface reports a usage page, the scripts now
  take interface 1 and say so (`control_candidates()` in `fb150_hid.py`); with
  a usage page reported, the strict `0xFF0A` check applies as before. To run
  without sudo, add a udev rule, for example `/etc/udev/rules.d/99-fb150.rules`:

  ```
  SUBSYSTEM=="usb", ATTRS{idVendor}=="2687", ATTRS{idProduct}=="fb01", MODE="0660", GROUP="plugdev"
  ```

  then `sudo udevadm control --reload && sudo udevadm trigger` and add your user
  to that group. The libusb backend takes interface 1 from the kernel HID
  driver while a script runs; the kernel registers it again afterwards.

```
python3 -m venv .venv
.venv/bin/pip install hidapi
.venv/bin/python scripts/query.py
```

Most scripts print the dongle's version reply (`02 01` or `02 FD`) at some point,
and it contains the dongle's BLE device address (`rx_sweep.py` only with
`--verbose` or on a version mismatch). Log files contain the same lines. Redact
the address before posting output or logs publicly.

## Protocol overview

Details: [docs/protocol.md](docs/protocol.md).

- Control interface: HID interface 1, usage page `0xFF0A`, 32-byte reports.
  Byte 0 is the length, byte 1 the opcode, then parameters in little-endian
  order. With hidapi, write a leading `00` (no report ID).
- Replies: ACK `02 FE`, NAK `02 FF`. Unknown opcodes in the application get
  `04 FF 02 30` (error `0x3002`).
- Application: `0x01` version, `0x09` DESTROY_IMAGE (restarts into the
  bootloader), radio test commands `0x0A`-`0x10` and `0x16`.
- Bootloader (same USB ID): `0xFD` version, `0xF8` READ_FLASH, `0xF9`
  WRITE_FLASH, `0xFA` ERASE, `0xFB` ENABLE_FIRMWARE, `0xFC` REBOOT.
- Flash layout: bootloader `0x0000-0x1FFF` (readable, no read protection),
  application `0x2000-0x1E7FF`. The bootloader starts the application only if
  the validity word at `0x2090` holds bytes 0-1 = complement of bytes 2-3.
- No signature check was seen (assumed from static analysis).

## Flashing

Step-by-step with observed results: [docs/flashing.md](docs/flashing.md).

Sequence: `query.py`, `destroy.py`, `boot_dump.py` (backup), `erase.py`,
`write_restore.py`, `enable.py`, `reboot.py`, `query.py`.

Safety rules:

1. **Back up right after DESTROY**, twice, and compare. Before DESTROY the
   application refuses to read the flash.
2. **WRITE only to `0x2000-0x1E7FF`.** The bootloader does not check addresses.
   A stray write could damage the bootloader.
3. **Validity word last.** `write_restore.py` keeps `0x2090-0x2093` at
   `FF FF FF FF` while writing. `enable.py --image <dump.bin>` reads the whole
   area `0x2000-0x1E7FF` back and sends ENABLE only if it is byte-identical to
   the file (the validity word is expected as `FF FF FF FF` on the device and
   `00 00 00 00` in the file). An interrupted write then leaves the dongle in
   the bootloader, where ERASE and WRITE can be repeated.
4. Check the mode before each step (bootloader: `02 FD` gives version 0.8).
5. One kind of device-changing command per script run. Check the output before the
   next step.
6. **Run `destroy.py` only if you can finish the whole cycle.** After DESTROY
   the dongle leaves the bootloader only through ERASE, WRITE, ENABLE and
   REBOOT. `destroy.py` checks that exactly one dongle with app 2.5 is connected
   and waits for you to type `DESTROY`. The ENABLE code is in `enable.py` and
   documented in [docs/protocol.md](docs/protocol.md).

`scripts/enable.py` sends the ENABLE_FIRMWARE frame
`0A FB E2 38 B4 35 1D C7 4B CA` (see [docs/protocol.md](docs/protocol.md);
`0A` here is the length byte, not TEST_TRANSMITTER, and `FB` is the opcode). It
sends it only if the whole application area read back from the device equals
the image file, and after you type `ENABLE`. Afterwards it reads the validity
word back and reports the result.

```
python scripts/boot_dump.py backup                 # after DESTROY, reads twice
python scripts/erase.py --backup backup/fb150_flash_02000-1E7FF.bin
python scripts/write_restore.py backup/fb150_flash_02000-1E7FF.bin
python scripts/enable.py --image backup/fb150_flash_02000-1E7FF.bin
python scripts/reboot.py
```

The scripts import `scripts/fb150_hid.py`; keep the files together. Dump and
image files are created as new files, readable only by you, and are never
overwritten.

Only the dongle's own backup has been written back so far. Building custom
firmware for the bootloader (linked at `0x2000`) has not been tried.

## Channel scanner

Details and example results: [docs/channel_scanner.md](docs/channel_scanner.md).

```
python scripts/rx_rssi_test.py 19                   # one channel
python scripts/rx_sweep.py --samples 50 --csv sweep.csv
python scripts/rx_sweep.py --drain-ms 2 --sample-us 0   # timing options, see docs
```

The scripts only send the version query, READ_RSSI, TEST_RECEIVER (type 0)
and TEST_END (type 0), each checked against an allowlist. They always end a
running test, even on errors or Ctrl-C. `--csv` and `--log` create new files; an
existing file stops the script before any device access.

For an always-on version with a web page (live spectrum, 24-hour waterfall,
Wi-Fi and Bluetooth names from the host), see
[contrib/radiowatch](contrib/radiowatch/README.md).

## Known limits

- **dBm offset unknown.** READ_RSSI returns a raw register value (`0x80` =
  invalid). Use it as a relative level.
- **Frequency mapping:** channel `k` = `2402 + 2*k` MHz (DTM convention); a
  load test is consistent with this mapping (position and width of one Wi-Fi
  channel match; the Wi-Fi channel was derived, not read from the access point,
  see [docs/channel_scanner.md](docs/channel_scanner.md)). This is not a level
  calibration.
- **Test commands always answer ACK**, even if the test did not start. Only
  changing RSSI values show that the receiver runs.
- A single-channel test gave higher raw values (25-27) than the sweep on the
  same channel (16-18). The reason is unclear. The idle raw level varied between
  runs and setups (roughly 16-18 in one setup, 20-24 in another, and it also
  changed between runs on the same setup); the cause has not been established.
  Compare channels within one run.
- Tested on one device and one firmware version only.

## Repository layout

```
README.md, README_DE.md, LICENSE
docs/banner.svg              README banner
docs/protocol.md            USB protocol, bootloader, flash layout
docs/flashing.md            flash cycle, safety rules, observed results
docs/channel_scanner.md     DTM receive-level scanner, example results
docs/notes/hidapi_timeout.md  lesson learned: hidapi read(n, 0) blocks
scripts/                    hidapi scripts (see table)
tests/                      offline unit tests with a hidapi stub (no device needed)
contrib/radiowatch/         always-on 2.4 GHz monitor with a web page (contribution)
```

| Script | Changes device | Purpose |
|---|---|---|
| `query.py` | no | version / hardware info (app mode) |
| `destroy.py` | **yes** | DESTROY_IMAGE, switch to bootloader (asks for confirmation) |
| `boot_dump.py` | no | read flash twice in bootloader mode and save if identical (new file, readable only by you) |
| `erase.py` | **yes** | ERASE of `0x2000-0x1E7FF`; needs `--backup`, compares, asks `ERASE` |
| `write_restore.py` | **yes** | write a backup back (file argument required, flash must be blank), validity word kept invalid |
| `enable.py` | **yes** | ENABLE_FIRMWARE; needs `--image`, full read-back compare, asks `ENABLE` |
| `reboot.py` | **yes** | REBOOT (asks `REBOOT` if the validity word is invalid) |
| `fb150_hid.py` | no | shared helpers (library, not run directly) |
| `rx_rssi_test.py` | no (RAM only) | DTM receiver test on one channel |
| `rx_sweep.py` | no (RAM only) | channel sweep 0-39 |

## Tests

The tests run without a device, with a stub instead of hidapi, and use only the
standard library:

```
python3 -m unittest discover -s tests
```

They also pass with `python3 -O`.

## Sources

- [galileo](https://pypi.org/project/galileo/): open-source Fitbit sync tool, version query layout.
- AllAboutCircuits, [Teardown Tuesday: Fitbit Charge](https://www.allaboutcircuits.com/news/teardown-tuesday-fitbit-charge-fitness-tracker/) (dongle board photo in the bonus section).
- TI, CC253x/CC254x User's Guide (SWRU191) and CC2540 datasheet (SWRS084).
- FCC ID [XRAFB150](https://fccid.io/XRAFB150) (grant date 2012-11-06).
- End of computer sync via Fitbit Connect (13 October 2022): [Android Police](https://www.androidpolice.com/fitbit-disconnect-connect-app-october/), [Thurrott](https://www.thurrott.com/wearables/fitbit/270755/fitbit-is-killing-desktop-sync).

## Legal

- Fitbit and Google are trademarks of their respective owners. The name Fitbit
  is used here only to describe the hardware. This project is not affiliated with, endorsed by or
  supported by Fitbit or Google.
- This repository contains no Fitbit firmware, no Fitbit software and no
  firmware dumps. It does contain two constants that were determined from the
  original software, the DESTROY and ENABLE codes, because they are needed for
  interoperability. Everything else is own description, interface details and
  own scripts.
- Only use it on your own devices and within the radio regulations that apply
  to you.

## License

[MIT](LICENSE)
