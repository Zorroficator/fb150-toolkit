"""ONE-SHOT: send ENABLE_FIRMWARE (bootloader only) after proving the flash is complete.

Usage: enable.py --image <dump.bin>
  <dump.bin>  the backup file that was written with write_restore.py (116736 bytes, taken
              right after DESTROY, validity word 00 00 00 00)

Before anything is sent that changes the device (all read-only):
  1. 02 FD must answer bootloader 0.8.
  2. The WHOLE application area 0x2000-0x1E7FF is read back (READ_FLASH) and compared
     byte for byte with the file. The device must hold the file with the validity word at
     0x2090-0x2093 still invalid (FF FF FF FF), because write_restore.py leaves it that way;
     the file itself holds 00 00 00 00 there. This one difference is expected, any other
     difference aborts.
  3. You type ENABLE.
After sending: the reply must be ACK (02 FE); then observe USB for 10 s, query 02 01 / 02 FD
and read the validity word back. Exit status is non-zero if any check fails."""
import argparse
import time
import hid
from fb150_hid import (VID, VALIDITY, VALIDITY_OFF, as_written, confirm, diff_report, hexs,
                       is_bootloader, is_valid_word, load_dump, open_control, read_app_area,
                       read_flash, readall, require_bootloader, send_query)

CODE = 3393963805
FRAME = bytes([0x0A, 0xFB]) + ((~CODE) & 0xFFFFFFFF).to_bytes(4, "little") + CODE.to_bytes(4, "little")
ACK = [0x02, 0xFE]


def query(h, frame):
    """Send a read-only frame (02 01 / 02 FD), return the first reply frame or None."""
    print(">>> OUT", hexs(frame))
    send_query(h, frame)
    fr = readall(h)
    return fr[0] if fr else None


def main():
    ap = argparse.ArgumentParser(description="ENABLE_FIRMWARE after a full read-back comparison.")
    ap.add_argument("--image", required=True,
                    help="backup file that was written (116736 bytes, validity word 00 00 00 00)")
    a = ap.parse_args()
    if FRAME != bytes.fromhex("0A FB E2 38 B4 35 1D C7 4B CA"):
        raise SystemExit("Internal error: frame constant mismatch - abort")
    dump = load_dump(a.image)
    expected = as_written(dump)

    ok = True
    h = open_control()
    try:
        # --- pre-checks, read-only ---
        require_bootloader(h)
        print("Reading back 0x2000-0x1E7FF for comparison with %s ..." % a.image)
        dev = read_app_area(h)
        n, first = diff_report(dev, expected)
        if n:
            hint = ""
            if is_valid_word(dev[VALIDITY_OFF:VALIDITY_OFF + 4]):
                hint = " The validity word is already valid (ENABLE done before?)."
            raise SystemExit("Device flash differs from the image in %d byte(s), first at 0x%X "
                             "(expected: the image with 0x2090-0x2093 = FF FF FF FF).%s "
                             "Abort, ENABLE NOT sent. Repeat write_restore.py (after erase.py) "
                             "if the write was interrupted." % (n, first, hint))
        print("Read-back matches the image (validity word still invalid, as expected).")
        confirm("ENABLE", [
            "ENABLE_FIRMWARE makes the application valid. After REBOOT the dongle starts it.",
            "The application area was read back completely and matches %s." % a.image])
        # --- the device-changing command ---
        print(">>> OUT", hexs(FRAME))
        h.write([0x00] + list(FRAME) + [0] * (32 - len(FRAME)))
        replies = readall(h, 3000)
        if not replies or replies[0] != ACK:
            print("RESULT: ENABLE was NOT acknowledged (expected 02 FE).")
            ok = False
    finally:
        try:
            h.close()
        except Exception:
            pass

    for i in range(10):
        time.sleep(1)
        n = len([x for x in hid.enumerate() if x["vendor_id"] == VID])
        print("t+%ds: %d Fitbit HID entries" % (i + 1, n))

    h = open_control()
    try:
        query(h, bytes([0x02, 0x01]))
        r = query(h, bytes([0x02, 0xFD]))
        if not is_bootloader(r):
            print("NOTE: bootloader 0.8 no longer answers 02 FD (dongle may have restarted).")
            ok = False
        else:
            after = read_flash(h, VALIDITY, VALIDITY + 3)
            print("Validity word after:  %s" % hexs(after))
            if is_valid_word(after):
                print("RESULT: validity word is VALID. Next step: reboot.py")
            else:
                print("RESULT: validity word is NOT valid - the dongle will stay in the "
                      "bootloader after a reboot.")
                ok = False
    finally:
        h.close()
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
