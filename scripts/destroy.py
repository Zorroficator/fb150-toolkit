"""ONE-SHOT: send DESTROY_IMAGE (dongle -> bootloader), then only observe.
Sends exactly one device-changing frame, after these checks:
  1. exactly one dongle (2687:fb01, control interface) is connected,
  2. it answers the application-mode version query (02 01) with app 2.5,
  3. you type DESTROY at the prompt.
WARNING: if the restore cycle (backup, ERASE, WRITE, ENABLE, REBOOT) is not completed, the
dongle stays in the bootloader and cannot be used for syncing."""
import argparse
import time
import hid
from fb150_hid import VID, drain_pending, pick_control
CODE = 4050327354
FRAME = bytes.fromhex("0A 09 3A 17 6B F1 C5 E8 94 0E")  # hdr(10, 0x09), code LE, ~code LE
VERSION_PREFIX = [0x16, 0x08, 0x02, 0x05]
CONFIRM_WORD = "DESTROY"


def build_frame():
    return bytes([0x0A, 0x09]) + CODE.to_bytes(4, "little") \
        + ((~CODE) & 0xFFFFFFFF).to_bytes(4, "little")


def show(tag):
    devs = [d for d in hid.enumerate() if d["vendor_id"] == VID]
    print(tag, "%d Fitbit HID entries" % len(devs))
    for d in devs:
        print("   pid=%04X if=%s up=%04X u=%04X prod=%r" % (
            d["product_id"], d.get("interface_number"), d.get("usage_page", 0),
            d.get("usage", 0), d.get("product_string")))
    return devs


def query_app_version(h):
    """Read-only 02 01. Returns the reply frame or aborts."""
    h.write([0x00, 0x02, 0x01] + [0] * 30)
    r = h.read(32, 2000)
    if not r:
        raise SystemExit("No answer to the version query (02 01) - not in application mode? "
                         "Abort, nothing sent")
    r = list(r[: r[0]]) if 2 <= r[0] <= 32 else list(r)
    print("02 01 ->", " ".join("%02X" % b for b in r))
    if r[:4] != VERSION_PREFIX:
        raise SystemExit("Not app firmware 2.5 (expected %s) - abort, nothing sent"
                         % " ".join("%02X" % b for b in VERSION_PREFIX))
    return r


def confirm():
    print()
    print("DESTROY_IMAGE switches the dongle into its bootloader. The application stays")
    print("unusable until the full cycle (backup, ERASE, WRITE, ENABLE, REBOOT) is done.")
    print("If the restore cycle is not completed, the dongle stays in the bootloader and")
    print("cannot be used for syncing.")
    print("Read docs/flashing.md first.")
    try:
        answer = input("Type %s to continue, anything else aborts: " % CONFIRM_WORD)
    except EOFError:
        raise SystemExit("No confirmation (no interactive input) - abort, nothing sent")
    if answer.strip() != CONFIRM_WORD:
        raise SystemExit("Not confirmed - abort, nothing sent")


def main():
    argparse.ArgumentParser(
        description="ONE-SHOT: send DESTROY_IMAGE (dongle restarts into its bootloader) after "
                    "checking for exactly one dongle with app 2.5 and asking you to type "
                    "DESTROY. Read docs/flashing.md first.").parse_args()
    if FRAME != build_frame():
        raise SystemExit("Internal error: frame constant mismatch - abort")
    show("BEFORE:")
    d = pick_control()
    h = hid.device()
    h.open_path(d["path"])
    try:
        drain_pending(h)
        query_app_version(h)
        confirm()
        print(">>> OUT", FRAME.hex(" ").upper())
        try:
            h.write([0x00] + list(FRAME) + [0] * (32 - len(FRAME)))
        except Exception as e:  # device may restart immediately
            print("    write error (restart?):", e)
        t0 = time.time()
        while time.time() - t0 < 3:
            try:
                r = h.read(32, 500)
            except Exception as e:
                print("    read error (restart?):", e)
                break
            if r:
                print("    IN ", " ".join("%02X" % b for b in r[: max(r[0], 2)]))
    finally:
        try:
            h.close()
        except Exception:
            pass

    for i in range(10):
        time.sleep(1)
        show("t+%ds:" % (i + 1))


if __name__ == "__main__":
    main()
