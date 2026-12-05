# FB150 USB protocol and bootloader

This page describes the USB HID protocol of the Fitbit FB150 wireless sync dongle
(TI CC2540F128) in application mode and in bootloader mode.

Every statement is marked:

- **verified**: observed on the device, or checked directly in the firmware or
  in the Fitbit Connect sync code (the location was checked, not guessed).
- **assumed**: a plausible interpretation that has not been proven.
- **unclear**: still open.

Sources: the opcode names come from the JavaScript sync component `BGSync` of
Fitbit Connect for Windows 2.0.2.7066 and from the open-source project
[galileo](https://pypi.org/project/galileo/). The behaviour was checked on one
dongle with app firmware 2.5 and bootloader 0.8 and by static analysis of a
flash dump of that dongle. Neither the dump nor any Fitbit code is part of this
repository.

## USB identity (verified)

| Item | Value |
|---|---|
| Vendor / product ID | `0x2687` / `0xFB01` |
| Product string | "Fitbit Base Station", manufacturer "Fitbit Inc." |
| Speed | Full Speed (12 Mb/s), no serial number |
| HID interfaces | 0 and 1, usage page `0xFF0A` |
| Control interface | interface 1 |

The bootloader reports the **same** USB ID, product string, HID layout and
location ID as the application. You can only tell the two modes apart by their
answers (see below).

## Frame format (verified)

- Reports are 32 bytes long. With hidapi, write a leading `00` (no report ID).
- Byte 0 is the frame length (including the length byte), byte 1 is the opcode,
  and the parameters follow in little-endian order. Pad the rest with zeros.
- The application only checks that the length is at least 2. It reads the
  parameters at fixed offsets, whatever the length byte says. Fitbit Connect
  itself sometimes sends wrong lengths. Always send full, zero-padded 32-byte
  reports with the correct length.
- Generic replies: ACK `02 FE`, NAK `02 FF`, NAK with error code `04 FF <code LE>`.
- Opcodes are given in hex here. `BGSync` defines them in decimal; for example
  READ_RSSI is decimal 16 = byte `0x10`.

## Application mode

### Version query `0x01` (verified)

`02 01` returns IN opcode `0x08` (hardware info):

```
16 08 | 02 05 | xx xx xx xx xx xx | 74 04 | 00 20 00 00 | FF E7 01 00 | 02 | 00
len op  ver    BLE address (6)      erase   fw start      fw end        ccIC  hw rev
```

| Field | Example | Meaning |
|---|---|---|
| version | `02 05` | app firmware 2.5 |
| address | 6 bytes | BLE device address (redacted here) |
| flashEraseTime | `0x0474` = 1140 | value as reported, unit unknown |
| firmwareStart | `0x00002000` | start of the application area |
| firmwareEnd | `0x0001E7FF` | end of the application area |
| ccIC | `2` | 128 KB chip variant (galileo test data: `1` = 256 KB) |
| hardwareRevision | `0` | extended reply format, not known to galileo |

`query.py` decodes this reply.

### DESTROY_IMAGE `0x09` (verified)

`0A 09 3A 17 6B F1 C5 E8 94 0E`: length byte `0x0A`, opcode `0x09`, then the
32-bit code 4050327354 in little-endian order, then its bitwise inverse in
little-endian order (`0x0A` here is the length byte, not TEST_TRANSMITTER). The application invalidates
itself and restarts into the bootloader immediately. The open HID handle fails
with a read error. The code is stored in the application firmware, so the
application executes this command, not the bootloader.

### Radio test commands (verified unless marked)

Apart from SET_TRANSMITTER_POWER (`0x0D`), `BGSync` defines these commands but
never calls them. They are most likely factory test commands (assumed).

| Opcode | Name | Frame | Notes |
|---|---|---|---|
| `0x0A` | TEST_TRANSMITTER | (not documented) | **transmits**, with no time limit in the code paths examined. Deliberately not documented in detail and not used by this project. |
| `0x0B` | TEST_RECEIVER | `04 0B <type> <ch>` | type 0 = DTM receiver test; channel 0-39 (values >= 40 are clamped to 39) |
| `0x0C` | TEST_END | `03 0C <type>` | type must match the running test, otherwise the test keeps running |
| `0x0D` | SET_TRANSMITTER_POWER | `03 0D <index>` (frame assumed) | used by Fitbit Connect at start-up; it does not lower the power of a DTM transmitter test, which sets its own level (static analysis; writes through computed pointers not excluded) |
| `0x0E` / `0x0F` | START / STOP_SAMPLING_RSSI | `04 0E <rate LE>` / `02 0F` | needs an active tracker connection, otherwise no effect (assumed from static analysis) |
| `0x10` | READ_RSSI | `02 10` | reply `03 09 <x>`, see below |
| `0x16` | SET_RECEIVER_GAIN | `03 16 <g>` | 0 = standard, 1 = high (RAM only) |

- **All test commands answer `02 FE`, whether they worked or not.** The status
  of the underlying link-layer call is discarded. An ACK does not mean that the
  test is running. Success can only be checked indirectly, for example by RSSI
  values that change.
- READ_RSSI returns the raw value of the radio's RSSI register (`0x80` = invalid
  or not ready). In idle state it returns `0x80`. During a DTM receiver test it
  returns changing values (verified on the device).
- The conversion of the raw value to dBm is **unknown**. TI documents an offset
  only for the CC2541; whether it applies to the CC2540 is unclear.
- No packet counter is reported over USB after TEST_END (verified: no
  asynchronous report within 2 s).
- Static analysis found no flash write in the code paths of these commands
  (assumed, well supported: calls through function pointers were not followed).
  Settings live in RAM, so unplugging the dongle resets them.

### Unknown opcodes (verified)

Any opcode the application does not know returns `04 FF 02 30`, a NAK with
error code `0x3002`. This includes the bootloader commands `0xF8` and `0xFD`.
In application mode the flash can therefore not be read over USB.

## Bootloader mode

### Commands (verified)

| Opcode | Name | Frame | Reply |
|---|---|---|---|
| `0xFD` | QUERY_BOOTLOADER_VERSION | `02 FD` | `15 FD` + same layout as the version reply (bootloader 0.8, address redacted) |
| `0xF8` | READ_FLASH | `08 F8 <words u16> <addr u32>` | `0xFC`, echo of word count and address, then data (4 bytes per word) |
| `0xF9` | WRITE_FLASH | `20 F9 <words u16> <addr u32> <24 bytes>` | ACK `02 FE` |
| `0xFA` | ERASE | `02 FA` | ACK, then erasing in the background |
| `0xFB` | ENABLE_FIRMWARE | `0A FB <~code LE> <code LE>` | ACK `02 FE` |
| `0xFC` | REBOOT | `02 FC` | ACK, then restart |

The bootloader answers the application's version query `02 01` with NAK `02 FF`.

- **READ_FLASH** reads at most 6 words (24 bytes) per frame. The reply length byte is
  always `0x20` (32-byte report), regardless of the word count `n`; the data starts at
  offset 8 and the rest of the report is padding. It also reads the
  bootloader area: **there is no read protection.**
- **WRITE_FLASH** converts the byte address to a word address and writes the
  24 bytes by flash DMA. **The bootloader does not check the address.** The host
  must keep every write inside `0x2000-0x1E7FF`, otherwise it could clear bits
  in the bootloader.
- **ERASE** sends the ACK first. The main loop then erases page by page
  (2 KB pages) from `0x2000` up to `0x1E800` (exclusive). The bootloader area is
  never erased. On the device, all 116,736 bytes of the area were `FF`
  afterwards and the bootloader was unchanged. `erase.py` waits 4 s before reading back.
- **ENABLE_FIRMWARE** checks the code and its inverse. It then writes the
  validity word (see below) and does **not** restart by itself. The code is
  stored in the bootloader, so the bootloader executes this command. The code
  is 3393963805, so the full frame is `0A FB E2 38 B4 35 1D C7 4B CA`
  (length byte `0x0A`, opcode `0xFB`, then the inverse, then the code, both
  little-endian; `0x0A` here is the length byte, not TEST_TRANSMITTER).
- **REBOOT** answers ACK and restarts after an internal delay counter.

### Flash layout (verified)

| Range | Content |
|---|---|
| `0x00000-0x01FFF` | bootloader (8 KB). Starts with a long jump. Forwards all interrupt vectors to `0x2000 + n`. |
| `0x02000-0x1E7FF` | application area (erased and written by the bootloader) |
| `0x1E800-0x1FFFF` | all `FF` on the tested device, including the lock bits, so the debug interface is **not** locked |

### Boot decision and validity word (verified)

At start-up the bootloader reads 4 bytes at `0x2090` (application offset `0x90`).
It jumps to the application only if **bytes 0-1 are the bitwise complement of
bytes 2-3**.

- DESTROY_IMAGE (in the application) sets this word to `00 00 00 00`, which
  is invalid.
- ENABLE_FIRMWARE writes the complement. On the device the result was
  `FF FF 00 00`. The static analysis had predicted `00 00 FF FF`. Both values
  are valid because the check is symmetric. Why the prediction was wrong has
  not been worked out.
- Flash can only clear bits (1 to 0) without an erase. ENABLE on a word that is
  already `00 00 00 00` therefore has no effect. Observed: ENABLE + REBOOT right
  after DESTROY left the dongle in the bootloader, and the flash was unchanged.
  The way back is the full cycle ERASE, WRITE, ENABLE, REBOOT (see
  [flashing.md](flashing.md)).
- The application started with `FF FF 00 00` in this word, so it does not
  check the original value of bytes 2-3 itself (verified for app 2.5).

### Open points

- No signature or checksum check of the image was seen in the bootloader or in
  `BGSync` (assumed from static analysis). The image is written raw.
- `flashEraseTime`: unit unknown.
- Error code `0x3002` in other situations.
