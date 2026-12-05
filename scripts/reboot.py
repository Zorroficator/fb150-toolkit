"""ONE-SHOT: send REBOOT (02 FC) from the bootloader, observe USB for 10 s, then read-only
02 01 / 02 FD.
Before sending (read-only): 02 FD must answer bootloader 0.8, and the validity word at
0x2090 is read. If it is valid, the application will start after the reboot. If it is NOT
valid, the dongle comes back in the bootloader; that is only useful to retry, so you must
type REBOOT to continue."""
import argparse
import time
import hid
from fb150_hid import (VALIDITY, VID, confirm, hexs, is_valid_word, open_control, read_flash,
                       readall, require_bootloader, send_query)

FRAME = bytes([0x02, 0xFC])
QUERIES = (bytes([0x02, 0x01]), bytes([0x02, 0xFD]))


def main():
    argparse.ArgumentParser(
        description="ONE-SHOT: send REBOOT from the bootloader. Asks you to type REBOOT only if "
                    "the validity word is invalid.").parse_args()
    h = open_control()
    try:
        require_bootloader(h)
        word = read_flash(h, VALIDITY, VALIDITY + 3)
        print("Validity word: %s" % hexs(word))
        if is_valid_word(word):
            print("Validity word is valid: the application starts after the reboot.")
        else:
            confirm("REBOOT", [
                "WARNING: the validity word is NOT valid. The dongle will come back in the",
                "bootloader, not in the application (run write_restore.py and enable.py first)."])
        print(">>> OUT", hexs(FRAME))
        try:
            h.write([0x00] + list(FRAME) + [0] * 30)
        except Exception as e:
            print("    write error (restart?):", e)
        readall(h, 3000)
    finally:
        try:
            h.close()
        except Exception:
            pass

    for i in range(10):
        time.sleep(1)
        print("t+%ds: %d Fitbit HID entries"
              % (i + 1, len([x for x in hid.enumerate() if x["vendor_id"] == VID])))

    h = open_control()
    try:
        for q in QUERIES:
            print(">>> OUT", hexs(q))
            send_query(h, q)
            readall(h)
    finally:
        h.close()


if __name__ == "__main__":
    main()
