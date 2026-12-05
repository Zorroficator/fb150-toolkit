"""ONE-SHOT: send ERASE (02 FA) in the bootloader, after proving that a backup exists.

Usage: erase.py --backup <dump.bin>
  <dump.bin>  backup of 0x2000-0x1E7FF taken right after DESTROY (116736 bytes, validity
              word 00 00 00 00), e.g. from boot_dump.py

Before ERASE (read-only): 02 FD must answer bootloader 0.8 and the WHOLE application area is
read from the device. ERASE is only offered if the device holds

  * the backup byte for byte (or the backup with the validity word FF FF FF FF, i.e. written
    but not yet enabled): "verified: equals backup", or
  * an interrupted write_restore.py: EVERY byte equals the byte write_restore.py would have
    written (the backup with the validity word FF FF FF FF) or is still FF: "partially
    written". The number of written and unwritten bytes is printed.
  * the same, except for up to 4 "half-programmed" bytes (power loss or unplugging during a
    write): a byte that is neither FF nor the expected byte, but has a 1 in every bit where
    the expected byte has a 1 (flash programming only turns bits from 1 to 0, so an aborted
    byte lies between FF and its target). Their number and the first address are printed.
    More than 4 such bytes, or any other deviating byte, abort.
    Caveat: where the backup byte is 00, EVERY device byte satisfies this test. Use only the
    backup taken from this very dongle: with a foreign backup (other dongle or firmware
    state), up to 4 device bytes that are not in the backup, where the backup holds 00, may
    pass as "half-programmed" and are lost by ERASE.

Any other content aborts without an override. A completely blank device (all FF) needs no
ERASE: the script says so and exits with status 0 without sending anything.
Then you must type ERASE. After sending: the reply must be ACK (02 FE), then the area is read
back and must be all FF. Exit status is non-zero if any check fails."""
import argparse
import time
from fb150_hid import (BASE, as_written, confirm, diff_report, hexs, load_dump, open_control,
                       read_app_area, require_bootloader)


# An aborted programming step can leave a few bytes between FF and their target value.
# The write granularity is a 24-byte packet and its alignment is not documented, so no
# word-alignment rule is applied; the count is simply capped.
MAX_HALF_PROGRAMMED = 4


def classify(dev, dump):
    """Returns (verdict, text, half). verdict: "blank", "equal", "partial" or "mismatch";
    half: list of offsets (relative to BASE) of the half-programmed bytes found (may be
    non-empty for "partial", and for "mismatch" caused by too many of them)."""
    if len(dev) != len(dump):
        return "mismatch", "length %d, expected %d" % (len(dev), len(dump)), []
    if dev == b"\xff" * len(dev):
        return "blank", "all FF", []
    exp = as_written(dump)
    n1, first1 = diff_report(dev, dump)
    n2, first2 = diff_report(dev, exp)
    if n1 == 0 or n2 == 0:
        return "equal", "Device flash equals the backup%s." % (" (validity word FF FF FF FF)" if n1 else ""), []
    bad = []
    half = []
    for i in range(len(dev)):
        if dev[i] == exp[i] or dev[i] == 0xFF:
            continue
        # half-programmed: all bits that are 1 in the expected byte are still 1 on the device
        # (never true for the validity word, where exp is FF and dev is not)
        if dev[i] & exp[i] == exp[i]:
            half.append(i)
        else:
            bad.append(i)
    if bad:
        return "mismatch", ("%d byte(s) are neither the expected byte nor FF, first at 0x%X"
                            % (len(bad), BASE + bad[0])), half
    if len(half) > MAX_HALF_PROGRAMMED:
        return "mismatch", ("%d half-programmed byte(s) (limit %d), first at 0x%X"
                            % (len(half), MAX_HALF_PROGRAMMED, BASE + half[0])), half
    written = sum(1 for i in range(len(dev)) if dev[i] == exp[i] and dev[i] != 0xFF)
    unwritten = sum(1 for i in range(len(dev)) if dev[i] == 0xFF and exp[i] != 0xFF)
    if half:
        return "partial", ("%d byte(s) written, %d byte(s) half-programmed (first at 0x%X), "
                           "%d byte(s) not yet written" % (written, len(half), BASE + half[0], unwritten)), half
    return "partial", "%d byte(s) written, %d byte(s) not yet written" % (written, unwritten), half


def main():
    ap = argparse.ArgumentParser(description="ERASE the application area after a verified backup.")
    ap.add_argument("--backup", required=True,
                    help="backup file (116736 bytes, validity word 00 00 00 00)")
    a = ap.parse_args()
    dump = load_dump(a.backup)

    h = open_control()
    ok = True
    try:
        require_bootloader(h)
        print("Reading 0x2000-0x1E7FF for comparison with %s ..." % a.backup)
        dev = read_app_area(h)
        verdict, detail, half = classify(dev, dump)
        if verdict == "blank":
            print("Application area is already blank (all FF): nothing to erase, ERASE NOT sent.")
            return
        if verdict == "mismatch":
            raise SystemExit("Device flash is neither the backup nor a partial write of it: %s. "
                             "Abort, ERASE NOT sent (no override)." % detail)
        print(detail)
        if verdict == "equal":
            proof = "verified: equals backup"
        else:
            if half:
                proof = ("partially written: every byte equals the backup or is still FF, except "
                         "%d half-programmed byte(s) (first at 0x%X), which ERASE resets (%s)"
                         % (len(half), BASE + half[0], detail))
            else:
                proof = ("partially written: every byte equals the backup or is still FF (%s)"
                         % detail)
        confirm("ERASE", [
            "ERASE wipes the application area 0x2000-0x1E7FF. The dongle stays in the",
            "bootloader until write_restore.py and enable.py have been run.",
            "Backup file: %s (116736 bytes, validity word 00 00 00 00)." % a.backup,
            "Device state: %s." % proof])
        print(">>> OUT 02 FA")
        h.write([0x00, 0x02, 0xFA] + [0] * 30)
        r = h.read(32, 2000)
        print("    IN ", hexs(r or []) or "(no reply)")
        if not r or list(r[:2]) != [0x02, 0xFE]:
            print("RESULT: ERASE was NOT acknowledged (expected 02 FE).")
            ok = False
        time.sleep(4)
        after = read_app_area(h)
        if after != b"\xff" * len(after):
            print("RESULT: read-back is NOT all FF.")
            ok = False
        else:
            print("RESULT: read-back is all FF (erased).")
    finally:
        h.close()
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
