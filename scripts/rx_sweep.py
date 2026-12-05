"""Channel sweep (DTM receiver + READ_RSSI) for Fitbit FB150 (CC2540, app firmware 2.5).

Usage:
  rx_sweep.py [--channels 0-39|17,19,21] [--samples 5] [--settle-ms 20]
              [--runs 1] [--drain-ms 2] [--sample-us 0]
              [--scale 14-40] [--short] [--label text]
              [--verbose] [--csv path] [--log path]

Sequence (hard-wired):
  1. 02 01 version (must start with 16 08 02 05, otherwise abort immediately)
  2. 02 10 once (idle baseline, expected 0x80)
  3. per channel k: 04 0B 00 k (ACK 02 FE) -> settle -> 02 10 N times -> 03 0C 00 (ACK 02 FE)
  4. whole channel list R times (--runs)
  5. 02 10 and 02 01 as a check

ONLY opcodes 0x01, 0x10, 0x0B (type 0), 0x0C (type 0) are sent.
If a receiver test is active, TEST_END is attempted exactly once on
error/timeout/Ctrl-C. Raw values = unsigned bytes (printed in decimal, hex only in the
raw value lists of the channel lines and for 0x80), 0x80 = invalid, no dBm conversion.
"""
import argparse
import os
import signal
import csv
import math
import statistics
import time
import hid

VID, PID = 0x2687, 0xFB01
ALLOWED_OPCODES = frozenset((0x01, 0x10, 0x0B, 0x0C))
VERSION_PREFIX = [0x16, 0x08, 0x02, 0x05]
ACK = [0x02, 0xFE]
RX_TIMEOUT_MS = 1000
INVALID = 0x80
BAR_WIDTH = 40
SCALE = (14, 40)   # raw value range of the bars (--scale)
DRAIN_MS = 2       # timeout of the drain() reads (--drain-ms), never 0
MAX_DEV = 3        # max. deviations per channel before aborting
MAX_DRAIN = 64     # max. pending reports discarded by one drain() before aborting

T0 = time.monotonic()
LOGFILE = None
VERBOSE = False


class Abort(Exception):
    pass


def _on_sigterm(signum, frame):
    raise KeyboardInterrupt("SIGTERM")


def now_ms():
    return int((time.monotonic() - T0) * 1000)


def out(msg=""):
    line = "[%7d ms] %s" % (now_ms(), msg) if msg else ""
    print(line, flush=True)
    if LOGFILE:
        LOGFILE.write(line + "\n")
        LOGFILE.flush()


def vout(msg):
    if VERBOSE:
        out(msg)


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


def show_in(r, force=False):
    if not (force or VERBOSE):
        return
    n = r[0] if r else 0
    if 2 <= n <= 32:
        extra = any(r[n:])
        out("    IN  %s%s" % (hexs(r[:n]), "   (raw length %d, bytes after frame != 0: %s)" % (len(r), hexs(r))
                              if extra else ""))
    else:
        out("    IN  (length %d implausible) raw: %s" % (n, hexs(r)))


def drain(h, fatal=True):
    """Read pending old reports briefly (DRAIN_MS timeout, > 0) and ALWAYS print them.
    At most MAX_DRAIN reports: a device that keeps sending aborts the sweep (fatal=True);
    with fatal=False (before TEST_END) the loop just stops and the caller carries on."""
    n = 0
    while True:
        r = h.read(32, DRAIN_MS)
        if not r:
            return
        out("    (old IN)")
        show_in(r, force=True)
        n += 1
        if n >= MAX_DRAIN:
            if fatal:
                raise Abort("Device keeps sending (more than %d pending reports)" % MAX_DRAIN)
            return


def send(h, fr):
    check_frame(fr)
    vout(">>> OUT %s" % hexs(fr))
    h.write([0x00] + fr + [0] * (32 - len(fr)))


def frame_of(r):
    return list(r[: r[0]]) if 2 <= r[0] <= 32 else list(r)


def txrx(h, fr, do_drain=True):
    if do_drain:
        drain(h)
    send(h, fr)
    r = h.read(32, RX_TIMEOUT_MS)
    if not r:
        raise Abort("Timeout (%d ms) after %s" % (RX_TIMEOUT_MS, hexs(fr)))
    show_in(r)
    return frame_of(r)


def read_rssi(h, do_drain=True, dev=None):
    """Returns the raw byte, or None on an unexpected reply (which is reported).
    Without drain: drain() once after a deviation (resync); dev = counter [n] per
    channel, more than MAX_DEV deviations -> abort."""
    r = txrx(h, [0x02, 0x10], do_drain=do_drain)
    if len(r) == 3 and r[0] == 0x03 and r[1] == 0x09:
        return r[2]
    out("    DEVIATION: unexpected RSSI reply %s (expected 03 09 <x>)" % hexs(r))
    if not do_drain:
        drain(h)
    if dev is not None:
        dev[0] += 1
        if dev[0] > MAX_DEV:
            raise Abort("more than %d deviations in this channel" % MAX_DEV)
    return None


def end_test(h, st):
    """TEST_END at most once per active test; resets test_active after ACK."""
    if not st["test_active"] or st["end_attempted"]:
        return
    # The drain is best effort: an interruption (Ctrl-C/SIGTERM) or a read error there must not
    # keep TEST_END from being sent. The flag is set immediately before the send, so TEST_END
    # is sent exactly once. The exception is re-raised after TEST_END has been handled.
    interrupted = None
    try:
        drain(h, fatal=False)  # TEST_END must still be sent even if the device keeps talking
    except BaseException as e:
        interrupted = e                    # remembered, re-raised after TEST_END
        try:
            out("    drain before TEST_END interrupted (%r) - sending TEST_END anyway" % (e,))
        except BaseException:
            pass                           # a failing log line must not keep TEST_END from being sent
    st["end_attempted"] = True
    send(h, [0x03, 0x0C, 0x00])
    st["end_sent"] = True
    st["end_count"] += 1
    r = h.read(32, RX_TIMEOUT_MS)
    if not r:
        raise Abort("Timeout after TEST_END")
    show_in(r)
    r = frame_of(r)
    if r != ACK:
        out("    DEVIATION: TEST_END not answered with ACK: %s" % hexs(r))
        raise Abort("TEST_END without ACK")
    st["test_active"] = False
    if interrupted is not None:
        raise interrupted


def parse_channels(s):
    res = []
    for part in s.split(","):
        part = part.strip()
        if not part:
            raise SystemExit("Empty element in --channels")
        try:
            if "-" in part:
                a, b = part.split("-", 1)
                a, b = int(a), int(b)
                if a > b:
                    raise SystemExit("Invalid range: %s" % part)
                res.extend(range(a, b + 1))
            else:
                res.append(int(part))
        except ValueError:
            raise SystemExit("Invalid element in --channels: %r" % part)
    if not res or any(not 0 <= k <= 39 for k in res):
        raise SystemExit("Only channels 0-39 allowed")
    return res


def parse_scale(txt):
    try:
        lo, hi = txt.split("-", 1)
        lo, hi = int(lo), int(hi)
    except ValueError:
        raise SystemExit("--scale in the format min-max, e.g. 14-40")
    if not 0 <= lo < hi <= 255:
        raise SystemExit("--scale: 0 <= min < max <= 255")
    return lo, hi


def pos(v):
    """Raw value -> bar position 0..BAR_WIDTH (absolute scale)."""
    lo, hi = SCALE
    return max(0, min(BAR_WIDTH, round(BAR_WIDTH * (v - lo) / (hi - lo))))


def bar(med, mx):
    """'#' up to median, '-' from median to max, '+' if max is above the end of the scale."""
    pm, px = pos(med), pos(mx)
    px = max(px, pm)
    line = "#" * pm + "-" * (px - pm)
    return "|" + line.ljust(BAR_WIDTH) + "|" + ("+" if mx > SCALE[1] else "")


def p90(v):
    s = sorted(v)
    return s[max(0, math.ceil(0.9 * len(s)) - 1)]


def summary(chans, runs, data, t_total, chan_durs, st, ver_ok, base, label, n_samples):
    out("")
    out("=== Summary%s ===" % (" [%s]" % label if label else ""))
    out("Idle baseline: %s" % ("0x%02X" % base if base is not None else "none"))
    out("Raw values in decimal, 0x80/invalid excluded. Bar: '#' up to median, '-' up to max, "
        "'+' = max above end of scale; scale %d..%d (%d characters)" % (SCALE[0], SCALE[1], BAR_WIDTH))
    out("Chan.  MHz   n    valid    invalid  min  max  Median    Mean   P90  Bar")
    for k in sorted(set(chans)):
        vals = [v for run in range(1, runs + 1) for v in data.get((run, k), []) if v is not None]
        valid = [v for v in vals if v != INVALID]
        bad = len(vals) - len(valid)
        if valid:
            out("%5d  %4d %3d  %7d  %9d  %3d  %3d  %6.1f  %6.1f  %3d  %s"
                % (k, 2402 + 2 * k, len(vals), len(valid), bad, min(valid), max(valid),
                   statistics.median(valid), statistics.mean(valid), p90(valid),
                   bar(statistics.median(valid), max(valid))))
        else:
            out("%5d  %4d %3d  %7d  %9d    -    -       -       -    -  (no valid values)"
                % (k, 2402 + 2 * k, len(vals), 0, bad))
    out("Total duration: %d ms, channels measured: %d, mean duration per channel: %s"
        % (t_total, len(chan_durs),
           "%.1f ms" % (sum(chan_durs) / len(chan_durs)) if chan_durs else "-"))
    if n_samples and t_total > 0:
        out("Sample rate: %d samples in %d ms = %.1f samples/s, %.2f ms per sample on average "
            "(incl. 0B/0C/settle)" % (n_samples, t_total, n_samples * 1000.0 / t_total,
                                       float(t_total) / n_samples))
    out("TEST_END sent (count): %d, test still active: %s"
        % (st["end_count"], "YES (!)" if st["test_active"] else "no"))
    out("Version check ok: %s" % ("yes" if ver_ok else "no"))


def main():
    global LOGFILE, VERBOSE, SCALE, DRAIN_MS
    ap = argparse.ArgumentParser(
        description="Receive-level sweep over DTM channels 0-39 (receive only, nothing is "
                    "transmitted).")
    ap.add_argument("--channels", default="0-39",
                    help="list and/or ranges, e.g. 0-39 or 17,19,21 (default 0-39)")
    ap.add_argument("--samples", type=int, default=5,
                    help="READ_RSSI calls per channel, 1-50 (default 5)")
    ap.add_argument("--settle-ms", type=int, default=20,
                    help="wait after TEST_RECEIVER in ms, 0-1000 (default 20)")
    ap.add_argument("--runs", type=int, default=1,
                    help="repetitions of the whole channel list, 1-20 (default 1)")
    ap.add_argument("--drain-ms", type=int, default=2,
                    help="timeout in ms of the read that clears old reports, 1-50, never 0 "
                         "(default 2)")
    ap.add_argument("--sample-us", type=int, default=0,
                    help="pause between two samples of a channel in microseconds, "
                         "0-1000000 (default 0)")
    ap.add_argument("--scale", default="14-40",
                    help="raw value range of the text bars as min-max (default 14-40)")
    ap.add_argument("--short", action="store_true",
                    help="no per-channel line, summary only")
    ap.add_argument("--label", default="",
                    help="free text, written to the summary and the CSV")
    ap.add_argument("--verbose", action="store_true", help="print every OUT/IN frame")
    ap.add_argument("--csv", default=None,
                    help="write all samples to this new CSV file (must not exist)")
    ap.add_argument("--log", default=None,
                    help="also write the output to this new file (must not exist)")
    a = ap.parse_args()
    signal.signal(signal.SIGTERM, _on_sigterm)   # treat SIGTERM like Ctrl-C (ends the test cleanly)
    chans = parse_channels(a.channels)
    if not 1 <= a.samples <= 50:
        raise SystemExit("--samples only 1-50")
    if not 1 <= a.runs <= 20:
        raise SystemExit("--runs only 1-20")
    if not 0 <= a.settle_ms <= 1000:
        raise SystemExit("--settle-ms only 0-1000")
    if not 1 <= a.drain_ms <= 50:
        raise SystemExit("--drain-ms only 1-50")
    if not 0 <= a.sample_us <= 1000000:
        raise SystemExit("--sample-us only 0-1000000")
    DRAIN_MS = a.drain_ms
    SCALE = parse_scale(a.scale)
    label = "".join(c if 32 <= ord(c) < 127 else "?" for c in a.label)
    VERBOSE = a.verbose
    for path in (a.csv, a.log):          # refuse before any device access
        if path and os.path.exists(path):
            raise SystemExit("%s already exists - not overwriting, abort, nothing sent" % path)

    if a.csv and a.log and os.path.realpath(a.csv) == os.path.realpath(a.log):
        raise SystemExit("--csv and --log must be different files - abort, nothing sent")

    d = pick()
    h = hid.device()
    h.open_path(d["path"])          # no command is sent yet
    csv_file = csv_w = None
    try:
        # output files are created last, so a failure here leaves no header-only CSV behind;
        # the CSV is flushed per row, so an abort of any kind keeps all rows measured so far
        if a.log:
            try:
                LOGFILE = open(a.log, "x", encoding="ascii", errors="replace")   # never append
            except FileExistsError:
                raise SystemExit("%s already exists - not overwriting, abort, nothing sent"
                                 % a.log)
        if a.csv:
            try:
                csv_file = open(a.csv, "x", newline="", encoding="ascii")   # never truncate
            except FileExistsError:
                raise SystemExit("%s already exists - not overwriting, abort, nothing sent"
                                 % a.csv)
            csv_w = csv.writer(csv_file)
            csv_w.writerow(["label", "run", "channel", "mhz", "sample_nr", "raw", "t_ms"])
            csv_file.flush()
    except BaseException:
        h.close()
        if LOGFILE:
            LOGFILE.close()
            LOGFILE = None
        raise
    st = {"test_active": False, "end_attempted": False, "end_sent": False, "end_count": 0}
    data = {}        # (run, channel) -> raw values
    rows = []        # CSV: run,channel,mhz,sample_nr,raw,t_ms
    chan_durs = []
    base = None
    ver_ok = False
    t_sweep = time.monotonic()
    try:
        out("Channels: %s | samples %d | settle %d ms | runs %d | label: %s"
            % (a.channels, a.samples, a.settle_ms, a.runs, label or "-"))
        try:
            r = txrx(h, [0x02, 0x01])
            if r[:4] != VERSION_PREFIX:
                out("Reply: %s" % hexs(r))
                raise SystemExit("Not app firmware 2.5 (expected %s) - abort without further commands"
                                 % hexs(VERSION_PREFIX))
            base = read_rssi(h)
            out("Idle: %s" % ("0x%02X" % base if base is not None else "invalid reply"))
            if base != INVALID:
                out("    DEVIATION: idle baseline is not 0x80")
            t_sweep = time.monotonic()
            for run in range(1, a.runs + 1):
                for k in chans:
                    t_k = time.monotonic()
                    # set flags BEFORE sending 0B
                    st["test_active"] = True
                    st["end_attempted"] = False
                    st["end_sent"] = False
                    r = txrx(h, [0x04, 0x0B, 0x00, k])
                    if r != ACK:
                        out("    DEVIATION: TEST_RECEIVER channel %d: %s instead of 02 FE" % (k, hexs(r)))
                        raise Abort("TEST_RECEIVER not answered with ACK")
                    if a.settle_ms:
                        time.sleep(a.settle_ms / 1000.0)
                    vals = []
                    dev = [0]
                    for i in range(1, a.samples + 1):
                        v = read_rssi(h, do_drain=(i == 1), dev=dev)
                        t_rel = int((time.monotonic() - t_sweep) * 1000)
                        vals.append(v)
                        row = (label, run, k, 2402 + 2 * k, i, "" if v is None else v, t_rel)
                        rows.append(row)
                        if csv_w:
                            csv_w.writerow(row)
                            csv_file.flush()
                        if a.sample_us and i < a.samples:
                            time.sleep(a.sample_us / 1e6)
                    data[(run, k)] = vals
                    end_test(h, st)
                    dur = int((time.monotonic() - t_k) * 1000)
                    chan_durs.append(dur)
                    if not a.short:
                        valid = [v for v in vals if v is not None and v != INVALID]
                        n_inv = len(vals) - len(valid)
                        out("R%d channel %2d  %4d MHz (DTM)  raw=%s  %s  0x80/invalid=%d  %d ms"
                            % (run, k, 2402 + 2 * k, "[" + " ".join(
                                "--" if v is None else "%02X" % v for v in vals) + "]",
                               ("min %d max %d med %.1f" % (min(valid), max(valid), statistics.median(valid))
                                if valid else "min - max - med -"), n_inv, dur))
        except (Abort, KeyboardInterrupt, Exception) as e:
            out("ABORT: %r" % (e,))
        finally:
            # Cleanup: TEST_END at most once if the receiver is active
            if st["test_active"] and not st["end_attempted"]:
                try:
                    end_test(h, st)
                except BaseException as e2:
                    out("ERROR during cleanup: %r" % (e2,))
        # Check only if no test is active any more
        if not st["test_active"] and base is not None:
            try:
                v = read_rssi(h)
                out("Idle check: %s" % ("0x%02X" % v if v is not None else "invalid reply"))
                if v != INVALID:
                    out("    DEVIATION: idle after test is not 0x80")
                r = txrx(h, [0x02, 0x01])
                ver_ok = r[:4] == VERSION_PREFIX
            except (Abort, Exception) as e:
                out("Check failed: %r" % (e,))
    finally:
        try:
            h.close()
        except Exception:
            pass
        t_total = int((time.monotonic() - t_sweep) * 1000)
        try:
            summary(chans, a.runs, data, t_total, chan_durs, st, ver_ok, base, label, len(rows))
        finally:
            if csv_file:
                csv_file.close()
                out("CSV written: %s (%d rows)" % (a.csv, len(rows)))
            if LOGFILE:
                LOGFILE.close()
                LOGFILE = None


if __name__ == "__main__":
    main()
