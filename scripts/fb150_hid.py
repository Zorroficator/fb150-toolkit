"""Shared helpers for the flashing scripts (bootloader phase). Keep this file next to them.
Every hidapi read() here has a timeout > 0 (see docs/notes/hidapi_timeout.md)."""
import os

import hid

VID, PID = 0x2687, 0xFB01
BASE, END = 0x2000, 0x1E800          # application area, END exclusive
IMAGE_SIZE = END - BASE              # 116736 bytes
VALIDITY = 0x2090                    # validity word 0x2090-0x2093
VALIDITY_OFF = VALIDITY - BASE
FLASH_END = 0x1FFFF
READ_REPLY_LEN = 0x20               # READ_FLASH reply length byte: always 32, whatever n is
WORDS = 6                            # words per READ_FLASH request
MAX_DRAIN = 64                       # max. pending reports to discard before aborting
ALLOWED = {0xFD, 0xF8}               # opcodes send() may transmit (read-only)
READ_QUERIES = (bytes([0x02, 0x01]), bytes([0x02, 0xFD]))   # the only frames send_query() may transmit


def create_private(path):
    """Create a NEW binary file (never overwrites), readable and writable only by you (0600)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        raise SystemExit("%s already exists - not overwriting, abort" % path)
    return os.fdopen(fd, "wb")


def hexs(b):
    return " ".join("%02X" % x for x in b)


def control_candidates(devs):
    """Control interfaces (interface 1) among hidapi entries of 2687:fb01.

    Returns (matches, fallback). macOS hidapi reports usage page 0xFF0A for the control
    interface; that strict match always wins. hidapi's Linux libusb backend reports usage
    page 0 for every interface (seen on a Raspberry Pi 5, Debian 13, paths like b'3-2:1.1').
    Only when NO entry reports a usage page does interface 1 alone decide (fallback=True)."""
    uniq = list({d["path"]: d for d in devs
                 if d.get("vendor_id") == VID and d.get("product_id") == PID}.values())
    strict = [d for d in uniq if d.get("usage_page") == 0xFF0A and d.get("interface_number") == 1]
    if strict:
        return strict, False
    if uniq and not any(d.get("usage_page") for d in uniq):
        return [d for d in uniq if d.get("interface_number") == 1], True
    return [], False


def pick_control():
    """Exactly one control interface of 2687:fb01, otherwise abort."""
    c, fallback = control_candidates(hid.enumerate(VID, PID))
    if len(c) != 1:
        raise SystemExit("Expected exactly one 2687:fb01 control interface, found %d - abort, "
                         "nothing sent" % len(c))
    if fallback:
        print("Note: no usage page reported (Linux libusb backend), using interface 1 (%r)"
              % (c[0]["path"],))
    return c[0]


def drain_pending(h, cap=MAX_DRAIN):
    """Discard old reports (100 ms timeout). Aborts if more than `cap` arrive."""
    n = 0
    while h.read(32, 100):
        n += 1
        if n > cap:
            raise SystemExit("Device keeps sending (more than %d pending reports) - abort, "
                             "nothing sent" % cap)
    return n


def open_control():
    h = hid.device()
    h.open_path(pick_control()["path"])
    try:
        drain_pending(h)
    except BaseException:
        h.close()
        raise
    return h


def readall(h, t=2000, cap=MAX_DRAIN):
    """Print and return all reports until the first timeout (at most `cap`)."""
    if t <= 0:
        raise SystemExit("Internal error: read timeout must be > 0")
    frames = []
    while True:
        try:
            r = h.read(32, t)
        except Exception as e:
            print("    read error (restart?):", e)
            return frames
        if not r:
            return frames
        fr = list(r[: max(r[0], 2)])
        print("    IN ", hexs(fr))
        frames.append(fr)
        if len(frames) >= cap:
            raise SystemExit("Device keeps sending (%d reports) - abort" % cap)


def send(h, frame):
    if frame[1] not in ALLOWED:
        raise SystemExit("Internal error: opcode 0x%02X not allowed here - abort" % frame[1])
    h.write([0x00] + list(frame) + [0] * (32 - len(frame)))


def send_query(h, frame):
    """Explicitly allowed read-only query path: exactly `02 01` (version / hardware info) or
    `02 FD` (bootloader version). Nothing else can go through here; opcodes that change the
    device are only sent by the confirmed code paths of their own scripts."""
    if bytes(frame) not in READ_QUERIES:
        raise SystemExit("Internal error: frame %s is not an allowed read-only query - abort"
                         % hexs(frame))
    h.write([0x00] + list(frame) + [0] * (32 - len(frame)))


def is_bootloader(r):
    return bool(r) and len(r) >= 4 and r[1] == 0xFD and r[2:4] == [0x00, 0x08]


def require_bootloader(h):
    """Read-only 02 FD; aborts unless bootloader 0.8 answers."""
    send(h, bytes([0x02, 0xFD]))
    r = h.read(32, 2000)
    print("02 FD ->", hexs(r or []))
    if not is_bootloader(r):
        raise SystemExit("Not bootloader 0.8 -> abort, nothing sent")


def check_range(start, end):
    if not (0 <= start <= end <= FLASH_END):
        raise SystemExit("Range must satisfy 0 <= start <= end <= 0x%X" % FLASH_END)
    if start % 4 != 0 or (end + 1) % 4 != 0:
        raise SystemExit("start must be 4-byte aligned and end+1 a multiple of 4")


def read_flash(h, start, end, progress=False):
    """READ_FLASH (0xF8) of start..end inclusive. The loop always terminates."""
    check_range(start, end)
    out = bytearray()
    addr = start
    while addr <= end:
        n = min(WORDS, (end + 1 - addr) // 4)
        if n < 1:
            raise SystemExit("Internal error: empty block at 0x%X - abort" % addr)
        send(h, bytes([0x08, 0xF8]) + n.to_bytes(2, "little") + addr.to_bytes(4, "little"))
        r = h.read(32, 2000)
        if not r:
            raise SystemExit("Timeout at 0x%X" % addr)
        if len(r) < 8 + 4 * n or r[0] != READ_REPLY_LEN or r[1] != 0xFC:
            raise SystemExit("Unexpected reply at 0x%X: %s" % (addr, bytes(r[:8]).hex(" ")))
        rn = int.from_bytes(bytes(r[2:4]), "little")
        ra = int.from_bytes(bytes(r[4:8]), "little")
        if rn != n or ra != addr:
            raise SystemExit("Echo mismatch: n=%d/%d addr=0x%X/0x%X" % (rn, n, ra, addr))
        out += bytes(r[8:8 + 4 * n])
        addr += 4 * n
        if progress and (addr - start) % 0x2000 == 0:
            print("   ... 0x%X" % addr, flush=True)
    return bytes(out)


def read_app_area(h):
    return read_flash(h, BASE, END - 1, progress=True)


def load_dump(path):
    """Backup file as taken right after DESTROY: 116736 bytes, validity word 00 00 00 00."""
    try:
        with open(path, "rb") as f:
            img = f.read()
    except OSError as e:
        raise SystemExit("Cannot read %s: %s" % (path, e))
    if len(img) != IMAGE_SIZE:
        raise SystemExit("%s: size %d, expected %d (0x%X-0x%X) - abort, nothing sent"
                         % (path, len(img), IMAGE_SIZE, BASE, END - 1))
    if img[VALIDITY_OFF:VALIDITY_OFF + 4] != b"\x00\x00\x00\x00":
        raise SystemExit("%s: validity word at 0x%X is %s, expected 00 00 00 00 (not a dump "
                         "taken right after DESTROY?) - abort, nothing sent"
                         % (path, VALIDITY, hexs(img[VALIDITY_OFF:VALIDITY_OFF + 4])))
    return img


def as_written(dump):
    """What write_restore.py puts on the device: the dump with the validity word FF FF FF FF."""
    img = bytearray(dump)
    img[VALIDITY_OFF:VALIDITY_OFF + 4] = b"\xff\xff\xff\xff"
    return bytes(img)


def diff_report(dev, exp):
    """Returns (number of differing bytes, address of the first difference or None)."""
    if len(dev) != len(exp):
        return max(len(dev), len(exp)), BASE
    bad = [i for i in range(len(dev)) if dev[i] != exp[i]]
    return len(bad), (BASE + bad[0] if bad else None)


def is_valid_word(w):
    """Bootloader rule: bytes 0-1 are the complement of bytes 2-3."""
    return w is not None and len(w) == 4 and w[0] == (~w[2]) & 0xFF and w[1] == (~w[3]) & 0xFF


def confirm(word, lines):
    print()
    for ln in lines:
        print(ln)
    try:
        answer = input("Type %s to continue, anything else aborts: " % word)
    except EOFError:
        raise SystemExit("No confirmation (no interactive input) - abort, nothing sent")
    if answer.strip() != word:
        raise SystemExit("Not confirmed - abort, nothing sent")
