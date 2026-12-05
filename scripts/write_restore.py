"""Write a backup back (WRITE 0xF9), only 0x2000-0x1E7FF.
Validity word 0x2090-0x2093 stays FF FF FF FF (= invalid, dongle stays in the
bootloader). Only ENABLE after a successful read-back makes it valid.
Packets consisting only of FF are skipped. Waits for ACK (02 FE) per packet, otherwise abort.

Usage: write_restore.py <dump.bin> [--image-out <path>]
  <dump.bin>   backup of 0x2000-0x1E7FF (exactly 116736 bytes) taken right after DESTROY
  --image-out  optional: also save the target image (backup with the validity word set
               to FF FF FF FF); never overwrites
Before writing, 0x2000-0x1E7FF is read and must be blank (all FF), otherwise run erase.py.
Afterwards run enable.py --image <dump.bin>, which compares the whole area before ENABLE."""
import argparse
import os
from fb150_hid import (BASE, END, VALIDITY_OFF, create_private, diff_report, load_dump,
                       open_control, read_app_area, require_bootloader)

REC = 24


def load_image(path):
    img = bytearray(load_dump(path))
    img[VALIDITY_OFF:VALIDITY_OFF + 4] = b"\xff\xff\xff\xff"
    return img


def main():
    ap = argparse.ArgumentParser(description="Write a flash backup back (0x2000-0x1E7FF).")
    ap.add_argument("dump", help="backup file, exactly 116736 bytes")
    ap.add_argument("--image-out", default=None,
                    help="also save the target image here (refuses to overwrite; created readable only by you)")
    a = ap.parse_args()

    img = load_image(a.dump)
    if a.image_out and os.path.exists(a.image_out):
        raise SystemExit("%s already exists - not overwriting, abort, nothing written" % a.image_out)

    h = open_control()
    sent = skipped = 0
    try:
        require_bootloader(h)
        print("Checking that 0x2000-0x1E7FF is blank ...")
        dev = read_app_area(h)
        n, first = diff_report(dev, b"\xff" * len(dev))
        if n:
            raise SystemExit("Application area is not blank (%d byte(s) differ from FF, first at "
                             "0x%X) -> abort, nothing written. Run erase.py first."
                             % (n, first))
        if a.image_out:
            with create_private(a.image_out) as f:   # new file, readable only by you
                f.write(img)
        for off in range(0, len(img), REC):
            chunk = bytes(img[off:off + REC])
            addr = BASE + off
            if not (BASE <= addr and addr + len(chunk) <= END and addr % 4 == 0
                    and len(chunk) % 4 == 0):
                raise SystemExit("Internal error: address/length check failed at 0x%X "
                                 "- abort" % addr)
            if chunk == b"\xff" * len(chunk):
                skipped += 1
                continue
            words = len(chunk) // 4
            chunk = chunk.ljust(REC, b"\xff")
            frame = bytes([0x20, 0xF9]) + words.to_bytes(2, "little") + addr.to_bytes(4, "little") + chunk
            if len(frame) != 32 or frame[1] != 0xF9:
                raise SystemExit("Internal error: bad frame at 0x%X - abort" % addr)
            h.write([0x00] + list(frame))
            r = h.read(32, 2000)
            if not r or r[:2] != [0x02, 0xFE]:
                raise SystemExit("No ACK at 0x%X: %s" % (addr, bytes(r or []).hex(" ")))
            sent += 1
            if sent % 500 == 0:
                print("   ... 0x%X (%d packets)" % (addr, sent), flush=True)
    finally:
        h.close()
    print("done: %d packets written, %d empty ones skipped. Next: enable.py --image <dump.bin>"
          % (sent, skipped))


if __name__ == "__main__":
    main()
