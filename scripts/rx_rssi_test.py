"""Radio receive test (DTM receiver) for Fitbit FB150 (CC2540, app firmware 2.5).

Usage:  python rx_rssi_test.py [channel 0-39, default 19] [--log path]

Sequence (hard-wired):
  1. 02 01 version (must start with 16 08 02 05, otherwise abort immediately)
  2. 02 10 READ_RSSI 3x (baseline)
  3. 04 0B 00 <k> TEST_RECEIVER (DTM, channel k)
  4. 02 10 10x at 100 ms intervals
  5. 03 0C 00 TEST_END, then read all reports for 2 s
  6. 02 10 and 02 01 as a check

ONLY opcodes 0x01, 0x10, 0x0B (type 0), 0x0C (type 0) are sent.
Once TEST_RECEIVER has been sent, TEST_END is guaranteed to be sent (exactly once),
also on error/timeout/Ctrl-C.
"""
import argparse
import os
import signal
import time
import hid

VID, PID = 0x2687, 0xFB01
ALLOWED_OPCODES = frozenset((0x01, 0x10, 0x0B, 0x0C))
VERSION_PREFIX = [0x16, 0x08, 0x02, 0x05]
RX_TIMEOUT_MS = 1000
MAX_DRAIN = 64     # max. pending reports discarded by one drain() before aborting

T0 = time.monotonic()
LOGFILE = None


class Abort(Exception):
    pass


def _on_sigterm(signum, frame):
    raise KeyboardInterrupt("SIGTERM")


def out(msg=""):
    line = "[%7d ms] %s" % (int((time.monotonic() - T0) * 1000), msg) if msg else ""
    print(line, flush=True)
    if LOGFILE:
        LOGFILE.write(line + "\n")
        LOGFILE.flush()


def hexs(b):
    return " ".join("%02X" % x for x in b)


def pick():
    c = list({d["path"]: d for d in hid.enumerate(VID, PID)
              if d.get("usage_page") == 0xFF0A and d.get("interface_number") == 1}.values())
    if len(c) != 1:
        raise SystemExit("Control interface not unique (%d matches) - abort" % len(c))
    return c[0]


def check_frame(fr):
    """Allowlist check; raises Abort for anything but the allowed frames."""
    def need(cond, msg):
        if not cond:
            raise Abort(msg)
    need(len(fr) >= 2 and fr[0] == len(fr), "Length byte mismatch: %r" % (fr,))
    op = fr[1]
    need(op in ALLOWED_OPCODES, "Opcode 0x%02X not on the allowlist" % op)
    if op in (0x01, 0x10):
        need(fr == [0x02, op], "Frame for 0x%02X must be 02 %02X" % (op, op))
    elif op == 0x0B:
        need(len(fr) == 4 and fr[2] == 0x00 and 0 <= fr[3] <= 39,
             "TEST_RECEIVER only type 0, channel 0-39")
    elif op == 0x0C:
        need(fr == [0x03, 0x0C, 0x00], "TEST_END only type 0")


def show_in(r):
    n = r[0] if r else 0
    if 2 <= n <= 32:
        extra = any(r[n:])
        out("    IN  %s%s" % (hexs(r[:n]), "   (raw length %d, bytes after frame != 0: %s)" % (len(r), hexs(r))
                              if extra else ""))
    else:
        out("    IN  (length %d implausible) raw: %s" % (n, hexs(r)))


def drain(h, fatal=True):
    """Read and print pending old reports (20 ms timeout), at most MAX_DRAIN of them.
    fatal=True: a device that keeps sending aborts; fatal=False (before TEST_END): just stop."""
    n = 0
    while True:
        r = h.read(32, 20)
        if not r:
            return
        out("    (old IN)")
        show_in(r)
        n += 1
        if n >= MAX_DRAIN:
            if fatal:
                raise Abort("Device keeps sending (more than %d pending reports)" % MAX_DRAIN)
            return


def send(h, fr):
    check_frame(fr)
    out(">>> OUT %s" % hexs(fr))
    h.write([0x00] + fr + [0] * (32 - len(fr)))


def txrx(h, fr):
    drain(h)
    send(h, fr)
    r = h.read(32, RX_TIMEOUT_MS)
    if not r:
        raise Abort("Timeout (%d ms) after %s" % (RX_TIMEOUT_MS, hexs(fr)))
    show_in(r)
    return list(r[: r[0]]) if 2 <= r[0] <= 32 else list(r)


def rssi_note(v):
    s = v - 256 if v > 127 else v
    return "RSSI raw 0x%02X = %d (int8 %d)%s" % (v, v, s, "  [0x80 = invalid]" if v == 0x80 else "  (0x80 = invalid)")


def read_rssi(h):
    r = txrx(h, [0x02, 0x10])
    if len(r) == 3 and r[0] == 0x03 and r[1] == 0x09:
        out("    " + rssi_note(r[2]))
        return r[2]
    out("    WARNING: unexpected RSSI reply (expected 03 09 <x>)")
    return None


def main():
    global LOGFILE
    ap = argparse.ArgumentParser(
        description="Receive-level test on one DTM channel (receive only, nothing is "
                    "transmitted): baseline, 10 readings during the receiver test, TEST_END.")
    ap.add_argument("channel", nargs="?", type=int, default=19,
                    help="DTM channel 0-39 (default 19)")
    ap.add_argument("--log", default=None,
                    help="also write the output to this new file (must not exist)")
    a = ap.parse_args()
    signal.signal(signal.SIGTERM, _on_sigterm)   # treat SIGTERM like Ctrl-C (ends the test cleanly)
    if not 0 <= a.channel <= 39:
        raise SystemExit("Channel must be 0-39")
    k = a.channel
    if a.log and os.path.exists(a.log):
        raise SystemExit("%s already exists - not overwriting, abort, nothing sent" % a.log)

    d = pick()
    if a.log:
        try:
            LOGFILE = open(a.log, "x", encoding="ascii", errors="replace")   # never append
        except FileExistsError:
            raise SystemExit("%s already exists - not overwriting, abort, nothing sent" % a.log)
    h = hid.device()
    h.open_path(d["path"])
    state = {"test_active": False, "end_attempted": False, "end_sent": False}
    base, during = [], []
    ver_ok = False
    try:
        out("Channel %d (0x%02X)" % (k, k))
        try:
            # 1. Version
            r = txrx(h, [0x02, 0x01])
            if r[:4] != VERSION_PREFIX:
                raise SystemExit("Not app firmware 2.5 (expected %s) - abort without further commands"
                                 % hexs(VERSION_PREFIX))
            # 2. Baseline
            for _ in range(3):
                base.append(read_rssi(h))
            # 3. Start receiver (set flag BEFORE sending)
            state["test_active"] = True
            r = txrx(h, [0x04, 0x0B, 0x00, k])
            if r != [0x02, 0xFE]:
                raise Abort("TEST_RECEIVER not answered with ACK 02 FE")
            # 4. Measurement
            for _ in range(10):
                during.append(read_rssi(h))
                time.sleep(0.1)
        except (Abort, KeyboardInterrupt, Exception) as e:
            out("ABORT: %r" % (e,))
        finally:
            # 5. Cleanup: TEST_END exactly once if the receiver was started
            if state["test_active"] and not state["end_attempted"]:
                try:
                    # Best effort: an interruption or read error in the drain must not keep
                    # TEST_END from being sent. The flag is set immediately before the send.
                    try:
                        drain(h, fatal=False)   # TEST_END must still be sent
                    except BaseException as e1:
                        try:
                            out("    drain before TEST_END interrupted (%r) - sending TEST_END "
                                "anyway" % (e1,))
                        except BaseException:
                            pass           # a failing log line must not keep TEST_END from being sent
                    state["end_attempted"] = True
                    send(h, [0x03, 0x0C, 0x00])
                    state["end_sent"] = True
                    r = h.read(32, RX_TIMEOUT_MS)
                    if not r:
                        raise Abort("Timeout after TEST_END")
                    show_in(r)
                    r = list(r[: r[0]]) if 2 <= r[0] <= 32 else list(r)
                    if r != [0x02, 0xFE]:
                        out("    DEVIATION: TEST_END not answered with ACK: %s" % hexs(r))
                        raise Abort("TEST_END without ACK")
                    out("2 s trailing read, all reports:")
                    end = time.monotonic() + 2.0
                    while time.monotonic() < end:
                        x = h.read(32, 200)
                        if x:
                            show_in(x)
                    state["test_active"] = False
                except BaseException as e2:
                    out("ERROR during cleanup: %r" % (e2,))
        # 6. Check (only if no test is active any more)
        if not state["test_active"] and base:
            try:
                read_rssi(h)
                r = txrx(h, [0x02, 0x01])
                ver_ok = r[:4] == VERSION_PREFIX
            except (Abort, Exception) as e:
                out("Check failed: %r" % (e,))
    finally:
        try:
            h.close()
        except Exception:
            pass
        out("")
        out("=== Summary (channel %d) ===" % k)
        bv = [x for x in base if x is not None]
        dv = [x for x in during if x is not None]
        out("Baseline values:   %s" % [("0x%02X" % x) if x is not None else None for x in base])
        if dv:
            ref = set(bv)
            diff = [x for x in dv if x not in ref]
            out("Values in test:    min 0x%02X max 0x%02X, n=%d, differing from baseline: %d"
                % (min(dv), max(dv), len(dv), len(diff)))
            out("                   %s" % ["0x%02X" % x for x in dv])
        else:
            out("Values in test:    none")
        out("TEST_END attempted: %s, sent: %s, test still active: %s"
            % ("yes" if state["end_attempted"] else "no (test never started)",
               "yes" if state["end_sent"] else "no",
               "YES (!)" if state["test_active"] else "no"))
        out("Version check ok: %s" % ("yes" if ver_ok else "no"))
        if LOGFILE:
            LOGFILE.close()
            LOGFILE = None


if __name__ == "__main__":
    main()
