"""Bootloader phase, READ-ONLY: 02 FD once, then flash dump (0xF8) twice + compare.
Only opcodes 0xFD and 0xF8 are allowed. Usage:
  boot_dump.py <output_dir> [start_hex end_hex]   (default 0x2000 0x1E7FF)
start must be 4-byte aligned, end+1 must be 4-byte aligned, start <= end <= 0x1FFFF."""
import argparse
import hashlib
import os
import hid
from fb150_hid import (FLASH_END, VID, create_private, drain_pending, is_bootloader,
                       read_flash, send)


def pick():
    devs = [d for d in hid.enumerate() if d["vendor_id"] == VID]
    for d in devs:
        print("   pid=%04X if=%s up=%04X path=%r" % (d["product_id"], d.get("interface_number"),
                                                  d.get("usage_page", 0), d["path"]))
    ctrl = list({d["path"]: d for d in devs
                 if d.get("usage_page") == 0xFF0A and d.get("interface_number") == 1}.values())
    if len(ctrl) != 1:
        raise SystemExit("Expected exactly one 2687:fb01 control interface, found %d - abort, "
                         "nothing sent" % len(ctrl))
    return ctrl[0]


def parse_range(a):
    """Validate the address range; the dump loop below then always terminates."""
    if (a.start is None) != (a.end is None):
        raise SystemExit("Give both start_hex and end_hex, or neither")
    if a.start is None:
        return 0x2000, 0x1E7FF
    try:
        start, end = int(a.start, 16), int(a.end, 16)
    except ValueError:
        raise SystemExit("start/end must be hexadecimal, e.g. 2000 1E7FF")
    if not (0 <= start <= end <= FLASH_END):
        raise SystemExit("Range must satisfy 0 <= start <= end <= 0x%X" % FLASH_END)
    if start % 4 != 0 or (end + 1) % 4 != 0:
        raise SystemExit("start must be 4-byte aligned and end+1 a multiple of 4 "
                         "(e.g. 0 1FFF or 2000 1E7FF)")
    return start, end


def main():
    ap = argparse.ArgumentParser(
        description="Read-only: read the flash twice in bootloader mode, compare, and save the "
                    "dump if both reads are identical. Only opcodes 0xFD and 0xF8 are sent.")
    ap.add_argument("outdir",
                    help="output directory (existing dump files are never overwritten)")
    ap.add_argument("start", nargs="?", help="start address, hex (default 2000)")
    ap.add_argument("end", nargs="?", help="last address, hex (default 1E7FF)")
    a = ap.parse_args()
    start, end = parse_range(a)
    p = os.path.join(a.outdir, "fb150_flash_%05X-%05X.bin" % (start, end))
    if os.path.exists(p):
        raise SystemExit("%s already exists - not overwriting, abort, nothing sent" % p)
    os.makedirs(a.outdir, exist_ok=True)
    h = hid.device()
    h.open_path(pick()["path"])
    try:
        drain_pending(h)
        print(">>> OUT 02 FD")
        send(h, bytes([0x02, 0xFD]))
        r = h.read(32, 2000)
        print("    IN ", " ".join("%02X" % b for b in (r or [])[: max((r or [2])[0], 2)]) or "(no reply)")
        if not is_bootloader(r):
            raise SystemExit("Not bootloader 0.8 -> abort (the application refuses READ_FLASH)")
        x = read_flash(h, start, end, progress=True)
        y = read_flash(h, start, end, progress=True)
    finally:
        h.close()
    hx, hy = hashlib.sha256(x).hexdigest(), hashlib.sha256(y).hexdigest()
    print("Length", len(x), "SHA-256 #1", hx)
    print("Length", len(y), "SHA-256 #2", hy)
    if hx != hy:
        raise SystemExit("Dumps differ -> not saved")
    with create_private(p) as f:     # new file, readable only by you
        f.write(x)
    print("saved:", p)


if __name__ == "__main__":
    main()
