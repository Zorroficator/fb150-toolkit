"""Offline tests for contrib/radiowatch: frame allowlist, sweep framing, cleanup, history, microwave."""
import os
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock as mock

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = tempfile.mkdtemp(prefix="radiowatch-test-")
os.environ["RW_DATA"] = DATA
sys.path.insert(0, os.path.join(HERE, "..", "contrib", "radiowatch"))
import radiowatch as rw  # noqa: E402

END = b"\x03\x0c\x00"


def pad(f):
    return b"\x00" + f + bytes(32 - len(f))


class FakeDongle:
    """Answers like app firmware 2.5 and records every report written (report ID and padding included)."""

    def __init__(self, fail_on_read=None):
        self.sent, self.reply, self.reads, self.fail_on_read = [], b"", 0, fail_on_read

    def write(self, fd, data):
        data = bytes(data)
        self.sent.append(data)
        if data == pad(b"\x02\x10"):
            self.reads += 1
            self.reply = b"\x03\x09\x30"
        else:
            self.reply = b"\x02\xfe"
        return len(data)

    def select(self, r, w, x, timeout):
        if self.fail_on_read and self.reads >= self.fail_on_read and self.sent[-1] == pad(b"\x02\x10"):
            return [], [], []
        return r, [], []

    def read(self, fd, n):
        return self.reply + bytes(64 - len(self.reply))


def make_dongle():
    d = rw.Dongle.__new__(rw.Dongle)
    d.fd, d.active = 99, False
    return d


class Allowlist(unittest.TestCase):
    def test_allows_only_the_listen_frames(self):
        for f in (b"\x02\x01", b"\x02\x10", END, b"\x04\x0b\x00\x00", b"\x04\x0b\x00\x27"):
            self.assertTrue(rw.Dongle.allowed(f), f.hex(" "))

    def test_refuses_everything_else(self):
        for f in (b"\x02\x09", b"\x02\x0a", b"\x02\xf9", b"\x02\xfa", b"\x02\xfb", b"\x02\xfc", b"\x02\xfd",
                  b"\x04\x0a\x00\x05", b"\x04\x0b\x00\x28", b"\x04\x0b\x01\x05", b"\x03\x0c\x01"):
            self.assertFalse(rw.Dongle.allowed(f), f.hex(" "))

    def test_refused_frame_is_never_written(self):
        d = make_dongle()
        with mock.patch("os.write") as w:
            with self.assertRaises(RuntimeError):
                d.txrx(b"\x02\x09")
            w.assert_not_called()


class Sweep(unittest.TestCase):
    def setUp(self):
        rw.STOP.clear()

    def test_each_channel_is_started_read_and_ended(self):
        fake, d = FakeDongle(), make_dongle()
        with mock.patch("os.write", fake.write), mock.patch("os.read", fake.read), \
                mock.patch("select.select", fake.select), mock.patch("time.sleep"):
            row, busy = d.sweep()
        self.assertEqual(len(row), rw.N)
        for k in range(rw.N):
            per = [bytes([0x04, 0x0B, 0x00, k])] + [b"\x02\x10"] * rw.SAMPLES + [END]
            start = k * len(per)
            self.assertEqual(fake.sent[start:start + len(per)], [pad(f) for f in per])
        self.assertEqual(len(fake.sent), rw.N * (rw.SAMPLES + 2))
        self.assertFalse(d.active)

    def test_close_ends_a_test_left_running_by_an_error(self):
        fake, d = FakeDongle(fail_on_read=3), make_dongle()
        with mock.patch("os.write", fake.write), mock.patch("os.read", fake.read), \
                mock.patch("select.select", fake.select), mock.patch("time.sleep"), mock.patch("os.close"):
            with self.assertRaises(RuntimeError):
                d.sweep()
            self.assertTrue(d.active)
            d.close()
        self.assertEqual(fake.sent[-1], pad(END))

    def test_stop_finishes_between_channels(self):
        fake, d = FakeDongle(), make_dongle()
        rw.STOP.set()
        try:
            with mock.patch("os.write", fake.write), mock.patch("os.read", fake.read), \
                    mock.patch("select.select", fake.select), mock.patch("time.sleep"):
                with self.assertRaises(SystemExit):
                    d.sweep()
        finally:
            rw.STOP.clear()
        self.assertEqual(fake.sent, [])
        self.assertFalse(d.active)


class History(unittest.TestCase):
    def test_reads_recent_minutes_and_skips_old_and_broken_lines(self):
        day = time.strftime("%Y-%m-%d")
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 3 * 3600))
        line = lambda t: "%s,24.0,1.5,%s,%s\n" % (t, ",".join(["0"] * rw.N), ",".join(["30"] * rw.N))
        with open(os.path.join(DATA, "minutes-%s.csv" % day), "w") as f:
            f.write("header\n" + line(old) + line(now) + "broken,line\n")
        rows = rw.history(1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][:3], [now, 1.5, 30])
        self.assertEqual(len(rows[0]), 2 + rw.N)


class Microwave(unittest.TestCase):
    def test_wide_upper_band_energy_starts_and_ends_an_event(self):
        rw.S.update({"mw_on": None, "mw_rows": 0, "mw_quiet": 0})
        rw.S["events"].clear()
        hot, quiet = [24] * 20 + [40] * 20, [24] * rw.N
        for _ in range(3):
            rw.detect_microwave(hot, 24)
        self.assertIsNotNone(rw.S["mw_on"])
        for _ in range(5):
            rw.detect_microwave(quiet, 24)
        self.assertIsNone(rw.S["mw_on"])
        kinds = [e["text"].split(" ")[1] for e in rw.S["events"]]
        self.assertEqual(kinds, ["off", "on,"])


def tearDownModule():
    shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
