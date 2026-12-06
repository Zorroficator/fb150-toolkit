import os
import tempfile
import unittest
import unittest.mock as mock

import common
from common import IMAGE_SIZE, hid, fb150_hid, make_dump, run_main

import boot_dump
import enable
import erase
import query
import reboot
import rx_rssi_test
import rx_sweep
import write_restore


def opcodes():
    return hid.sent_opcodes()


class ReadFlashLength(unittest.TestCase):
    def test_good_length(self):
        hid.reset("boot")
        h = hid.device()
        data = fb150_hid.read_flash(h, 0x2000, 0x2017)
        self.assertEqual(len(data), 24)

    def test_length_byte_is_constant(self):
        """The bootloader always answers with length byte 0x20, whatever n is."""
        self.assertEqual(fb150_hid.READ_REPLY_LEN, 0x20)
        for n in range(1, 7):
            hid.reset("boot")
            h = hid.device()
            fb150_hid.send(h, bytes([0x08, 0xF8]) + n.to_bytes(2, "little")
                           + (0x2000).to_bytes(4, "little"))
            self.assertEqual(h.read(32, 100)[0], 0x20)
            hid.reset("boot")
            data = fb150_hid.read_flash(hid.device(), 0x2000, 0x2000 + 4 * n - 1)
            self.assertEqual(len(data), 4 * n)

    def test_validity_word_n1(self):
        hid.reset("boot")
        hid.FLASH[0x2090:0x2094] = bytes([0xFF, 0xFF, 0x00, 0x00])
        word = fb150_hid.read_flash(hid.device(), fb150_hid.VALIDITY, fb150_hid.VALIDITY + 3)
        self.assertEqual(word, bytes([0xFF, 0xFF, 0x00, 0x00]))

    def test_short_last_block(self):
        """0-0x1FFF = 2048 words = 341 blocks of 6 + a last block of n=2."""
        hid.reset("boot")
        for i in range(0x2000):
            hid.FLASH[i] = i % 251
        data = fb150_hid.read_flash(hid.device(), 0, 0x1FFF)
        self.assertEqual(data, bytes(hid.FLASH[:0x2000]))
        self.assertEqual(hid.SENT[-1][2], 2)         # last request: n = 2

    def test_wrong_length_byte(self):
        hid.reset("boot", bad_len=True)
        with self.assertRaises(SystemExit) as cm:
            fb150_hid.read_flash(hid.device(), 0x2000, 0x2017)
        self.assertIn("Unexpected reply", str(cm.exception))

    def test_old_formula_length_byte_rejected(self):
        """Length byte 8 + 4*n (n=1: 0x0C) is not what the bootloader sends."""
        hid.reset("boot")
        h = hid.device()
        real = h.write

        def write(data):
            real(data)
            h.q[-1][0] = 8 + 4 * data[3]
        h.write = write
        with self.assertRaises(SystemExit):
            fb150_hid.read_flash(h, 0x2090, 0x2093)


def drain_fails_when_not_fatal(module):
    """Wrapper around module.drain: the drain right before TEST_END (fatal=False) fails."""
    orig = module.drain

    def drain(h, fatal=True):
        if not fatal:
            raise OSError("simulated read error")
        return orig(h, fatal=fatal)
    return drain


class TestEndOnInterrupt(unittest.TestCase):
    """TEST_END must go out exactly once, whatever happens before and during it."""

    def _check_interrupt(self, module, argv):
        # RSSI read 1 (a real measurement) is interrupted; the drain before TEST_END then
        # finds the still queued RSSI reply as read 2, which is interrupted as well.
        hid.reset("app", interrupt_rssi=(1, 2))
        with tempfile.TemporaryDirectory() as td:
            argv = [a.replace("@", td) for a in argv]
            code, out = run_main(module, argv)
        self.assertEqual(opcodes().count(0x0C), 1, out)
        self.assertEqual(opcodes().count(0x0B), opcodes().count(0x0C))
        self.assertFalse(hid.STATE["test"])
        self.assertIn("drain before TEST_END interrupted", out)
        self.assertIn("KeyboardInterrupt", out)      # the measurement itself was interrupted

    def test_rx_rssi_test(self):
        self._check_interrupt(rx_rssi_test, ["19"])

    def test_rx_sweep(self):
        self._check_interrupt(rx_sweep, ["--channels", "19", "--samples", "3", "--short"])

    def test_normal_run_sends_end_once(self):
        hid.reset("app")
        run_main(rx_rssi_test, ["19"])
        self.assertEqual(opcodes().count(0x0C), 1)

    def test_rssi_test_log_failure_in_handler(self):
        """out() raises (e.g. BrokenPipeError after `| head`) in the drain handler."""
        hid.reset("app")
        orig = rx_rssi_test.out

        def out(msg=""):
            if "drain before TEST_END" in msg:
                raise BrokenPipeError("simulated")
            return orig(msg)
        with mock.patch.object(rx_rssi_test, "drain", drain_fails_when_not_fatal(rx_rssi_test)), \
                mock.patch.object(rx_rssi_test, "out", out):
            run_main(rx_rssi_test, ["19"])
        self.assertEqual(opcodes().count(0x0C), 1)
        self.assertFalse(hid.STATE["test"])

    def _active_state(self):
        hid.reset("app")
        h = hid.device()
        rx_sweep.send(h, [0x04, 0x0B, 0x00, 19])
        h.read(32, 100)                                  # ACK of TEST_RECEIVER
        return h, {"test_active": True, "end_attempted": False, "end_sent": False,
                   "end_count": 0}

    def test_sweep_log_failure_in_handler(self):
        h, st = self._active_state()

        def out(msg=""):
            raise BrokenPipeError("simulated")
        with mock.patch.object(rx_sweep, "drain", drain_fails_when_not_fatal(rx_sweep)), \
                mock.patch.object(rx_sweep, "out", out), \
                mock.patch.object(rx_sweep, "show_in", lambda *a, **k: None):
            with self.assertRaises(OSError):             # the drain error is re-raised afterwards
                rx_sweep.end_test(h, st)
        self.assertEqual(opcodes().count(0x0C), 1)
        self.assertFalse(hid.STATE["test"])

    def test_sweep_drain_read_error_sends_end_then_raises(self):
        h, st = self._active_state()
        with mock.patch.object(rx_sweep, "drain", drain_fails_when_not_fatal(rx_sweep)):
            with self.assertRaises(OSError):
                rx_sweep.end_test(h, st)
        self.assertEqual(opcodes().count(0x0C), 1)
        self.assertEqual(st["end_count"], 1)
        self.assertFalse(st["test_active"])

    def test_sweep_stops_after_drain_read_error(self):
        hid.reset("app")
        with mock.patch.object(rx_sweep, "drain", drain_fails_when_not_fatal(rx_sweep)):
            code, out = run_main(rx_sweep, ["--channels", "19,20", "--samples", "2", "--short"])
        self.assertEqual(opcodes().count(0x0C), 1, out)
        self.assertEqual(opcodes().count(0x0B), 1, out)  # channel 20 was never started
        self.assertIn("ABORT", out)


class EraseTest(unittest.TestCase):
    def setUp(self):
        self.dump = make_dump()
        self.exp = fb150_hid.as_written(self.dump)
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.path = os.path.join(self.td.name, "backup.bin")
        with open(self.path, "wb") as f:
            f.write(self.dump)

    def run_erase(self, flash, answers=("ERASE",), argv=None):
        hid.reset("boot", flash=flash)
        return run_main(erase, argv or ["--backup", self.path], answers)

    def test_equal_to_backup(self):
        code, out = self.run_erase(self.dump)
        self.assertEqual(code, 0, out)
        self.assertIn(0xFA, opcodes())
        self.assertIn("verified: equals backup", out)

    def test_equal_with_validity_ff(self):
        code, out = self.run_erase(self.exp)
        self.assertEqual(code, 0, out)
        self.assertIn(0xFA, opcodes())

    def test_partially_written(self):
        part = bytearray(b"\xff" * len(self.exp))
        part[:0x4000] = self.exp[:0x4000]
        code, out = self.run_erase(bytes(part))
        self.assertEqual(code, 0, out)
        self.assertIn(0xFA, opcodes())
        self.assertIn("partially written: every byte equals the backup or is still FF", out)
        self.assertRegex(out, r"\d+ byte\(s\) written, \d+ byte\(s\) not yet written")

    def test_foreign_file(self):
        foreign = bytearray(self.exp)
        foreign[0x500] ^= 0x55
        code, out = self.run_erase(bytes(foreign))
        self.assertNotEqual(code, 0)
        self.assertNotIn(0xFA, opcodes())

    def test_partial_with_one_foreign_byte(self):
        part = bytearray(b"\xff" * len(self.exp))
        part[:0x4000] = self.exp[:0x4000]
        part[0x100] &= 0xFD        # clears a bit that is 1 in the backup (0x26 -> 0x24): foreign
        self.assertNotEqual(part[0x100], self.exp[0x100])
        code, out = self.run_erase(bytes(part))
        self.assertNotEqual(code, 0)
        self.assertNotIn(0xFA, opcodes())

    def _partial_flash(self, validity=None, size=0x4000):
        part = bytearray(b"\xff" * len(self.exp))
        part[:size] = self.exp[:size]
        if validity is not None:
            part[common.VOFF:common.VOFF + 4] = validity
        return bytes(part)

    def test_classify_partial_requires_ff_validity_word(self):
        base = self._partial_flash()
        self.assertEqual(erase.classify(base, self.dump)[0], "partial")
        # (a) intact firmware that is a subset of the file, validity word as after ENABLE
        # (b) validity word 00 00 00 00 (as in the backup), content otherwise matching
        # (c) validity word partly FF
        for word in (b"\xff\xff\x00\x00", b"\x00\x00\x00\x00", b"\x00\x00\xff\xff"):
            verdict, detail, half = erase.classify(self._partial_flash(word), self.dump)
            self.assertEqual(verdict, "mismatch", (word, detail))

    def _half_idx(self, n):
        """n offsets inside the written part whose backup byte has >= 2 zero bits (not 00)."""
        idx = [i for i in range(0x10, 0x4000)
               if bin(self.exp[i] ^ 0xFF).count("1") >= 2 and self.exp[i] != 0x00]
        return idx[:n]

    def _half_flash(self, n, foreign=0):
        """Partial flash with n half-programmed bytes (backup byte plus its lowest 0 bit set)
        and `foreign` bytes that have a backup 1 bit cleared."""
        part = bytearray(self._partial_flash())
        idx = self._half_idx(n + foreign)
        for i in idx[:n]:
            e = self.exp[i]
            part[i] = e | (~e & -(~e & 0xFF) & 0xFF)
            self.assertNotIn(part[i], (e, 0xFF))
            self.assertEqual(part[i] & e, e)
        for i in idx[n:]:
            part[i] = self.exp[i] & 0xFE if self.exp[i] & 1 else self.exp[i] & 0xFD
            self.assertNotEqual(part[i], self.exp[i])
            self.assertNotEqual(part[i] & self.exp[i], self.exp[i])
        return bytes(part), idx

    def test_classify_half_programmed_tolerated_up_to_four(self):
        for n in (1, 4):
            flash, idx = self._half_flash(n)
            verdict, detail, half = erase.classify(flash, self.dump)
            self.assertEqual(verdict, "partial", detail)
            self.assertIn("%d byte(s) half-programmed (first at 0x%X)" % (n, fb150_hid.BASE + idx[0]),
                          detail)
            self.assertRegex(detail, r"\d+ byte\(s\) written, .*\d+ byte\(s\) not yet written")
        flash, idx = self._half_flash(5)
        verdict, detail, half = erase.classify(flash, self.dump)
        self.assertEqual(verdict, "mismatch", detail)
        self.assertIn("5 half-programmed", detail)
        self.assertIn("0x%X" % (fb150_hid.BASE + idx[0]), detail)

    def test_classify_half_programmed_plus_foreign_is_mismatch(self):
        flash, idx = self._half_flash(2, foreign=1)
        verdict, detail, half = erase.classify(flash, self.dump)
        self.assertEqual(verdict, "mismatch", detail)
        self.assertIn("0x%X" % (fb150_hid.BASE + idx[2]), detail)

    def test_classify_half_programmed_direction(self):
        i = 0x20
        for e, d, want in ((0x10, 0x30, "partial"), (0x30, 0x10, "mismatch")):
            dump = bytearray(self.dump)
            dump[i] = e
            dev = bytearray(self._partial_flash())
            dev[i] = d
            self.assertEqual(erase.classify(bytes(dev), bytes(dump))[0], want, (e, d))

    def test_classify_validity_word_nonff_is_always_mismatch(self):
        for k in range(4):
            for val in (0x00, 0x7F, 0xFE):
                word = bytearray(b"\xff" * 4)
                word[k] = val
                verdict, detail, half = erase.classify(self._partial_flash(bytes(word)), self.dump)
                self.assertEqual(verdict, "mismatch", (k, val, detail))

    def test_erase_half_programmed_end_to_end(self):
        flash, idx = self._half_flash(1)
        code, out = self.run_erase(flash)
        self.assertEqual(code, 0, out)
        self.assertEqual(opcodes().count(0xFA), 1)
        self.assertIn("half-programmed", out)
        self.assertIn("partially written: every byte equals the backup or is still FF, except 1 "
                      "half-programmed byte(s) (first at 0x%X)" % (fb150_hid.BASE + idx[0]), out)

    def test_erase_refuses_five_half_programmed(self):
        code, out = self.run_erase(self._half_flash(5)[0])
        self.assertNotEqual(code, 0)
        self.assertNotIn(0xFA, opcodes())

    def test_enable_stays_strict_on_half_programmed(self):
        full = bytearray(self.exp)
        i = self._half_idx(1)[0]
        e = full[i]
        full[i] = e | (~e & -(~e & 0xFF) & 0xFF)
        self.assertNotEqual(full[i], e)
        hid.reset("boot", flash=bytes(full))
        code, out = run_main(enable, ["--image", self.path], ["ENABLE"])
        self.assertNotEqual(code, 0, out)
        self.assertNotIn(0x0A, opcodes())     # ENABLE frame (0A FB ...) not sent
        self.assertNotIn(0xFA, opcodes())

    def test_write_restore_refuses_any_non_blank_flash(self):
        # write_restore.py rejects every flash that is not blank, so a flash that contains
        # a half-programmed byte is refused for that reason alone (not because of the byte).
        hid.reset("boot", flash=self._half_flash(1)[0])
        code, out = run_main(write_restore, [self.path])
        self.assertNotEqual(code, 0, out)
        self.assertNotIn(0xF9, opcodes())

    def _zero_target(self, zeros):
        """(dump, exp) whose backup holds 00 at the given offsets."""
        dump = bytearray(self.dump)
        for i in zeros:
            dump[i] = 0x00
        return bytes(dump), fb150_hid.as_written(bytes(dump))

    def test_classify_zero_target_accepts_any_byte_as_half_programmed(self):
        # Documented limit (W1): where the backup byte is 00, every device byte passes the
        # half-programmed test, so up to 4 foreign bytes there are lost by ERASE.
        zeros = [0x100, 0x200, 0x300, 0x400, 0x500]
        dump, exp = self._zero_target(zeros)
        dev = bytearray(exp[:0x4000] + b"\xff" * (len(exp) - 0x4000))
        dev[zeros[0]] = 0x5A
        verdict, detail, half = erase.classify(bytes(dev), dump)
        self.assertEqual(verdict, "partial", detail)
        self.assertEqual(half, [zeros[0]])
        for z in zeros:
            dev[z] = 0x5A
        verdict, detail, half = erase.classify(bytes(dev), dump)
        self.assertEqual(verdict, "mismatch", detail)
        self.assertEqual(len(half), 5)
        self.assertIn("5 half-programmed", detail)

    def test_classify_half_programmed_at_write_frontier(self):
        i = self._half_idx(1)[0]
        e = self.exp[i]
        dev = bytearray(b"\xff" * len(self.exp))
        dev[:i] = self.exp[:i]
        dev[i] = e | (~e & -(~e & 0xFF) & 0xFF)
        self.assertNotIn(dev[i], (e, 0xFF))
        verdict, detail, half = erase.classify(bytes(dev), self.dump)
        self.assertEqual(verdict, "partial", detail)
        self.assertEqual(half, [i])

    def test_classify_blank_plus_one_half_programmed_byte(self):
        i = self._half_idx(1)[0]
        e = self.exp[i]
        dev = bytearray(b"\xff" * len(self.exp))
        dev[i] = e | (~e & -(~e & 0xFF) & 0xFF)
        self.assertNotIn(dev[i], (e, 0xFF))
        verdict, detail, half = erase.classify(bytes(dev), self.dump)
        self.assertEqual(verdict, "partial", detail)
        self.assertEqual(half, [i])
        self.assertIn("0 byte(s) written", detail)

    def test_erase_refuses_enabled_subset(self):
        code, out = self.run_erase(self._partial_flash(b"\xff\xff\x00\x00"))
        self.assertNotEqual(code, 0)
        self.assertNotIn(0xFA, opcodes())

    def test_erase_refuses_zero_validity_partial(self):
        code, out = self.run_erase(self._partial_flash(b"\x00\x00\x00\x00"))
        self.assertNotEqual(code, 0)
        self.assertNotIn(0xFA, opcodes())

    def test_interrupted_write_restore_then_erase(self):
        """write_restore.py stops after K packets (NAK), erase.py then sees 'partial'."""
        for k in (1, 2000, 4500):
            with self.subTest(k=k):
                hid.reset("boot", stop_after_writes=k)
                code, out = run_main(write_restore, [self.path])
                self.assertNotEqual(code, 0, out)
                self.assertEqual(opcodes().count(0xF9), k + 1)       # the K+1th got a NAK
                self.assertNotIn(0xFA, opcodes())
                del hid.SENT[:]
                code, out = run_main(erase, ["--backup", self.path], ["ERASE"])
                self.assertEqual(code, 0, out)
                self.assertIn("partially written", out)
                self.assertEqual(opcodes().count(0xFA), 1)
                self.assertEqual(bytes(hid.FLASH[0x2000:0x1E800]), b"\xff" * IMAGE_SIZE)

    def test_blank_needs_no_erase(self):
        code, out = self.run_erase(b"\xff" * len(self.exp))
        self.assertEqual(code, 0, out)
        self.assertNotIn(0xFA, opcodes())
        self.assertIn("nothing to erase", out)

    def test_no_override_option(self):
        removed = "--allow-" + "mismatch"      # the old override must stay gone
        code, out = self.run_erase(self.dump, argv=["--backup", self.path, removed])
        self.assertNotEqual(code, 0)
        self.assertNotIn(0xFA, opcodes())

    def test_wrong_confirmation(self):
        code, out = self.run_erase(self.dump, answers=("no",))
        self.assertNotEqual(code, 0)
        self.assertNotIn(0xFA, opcodes())


class QueryPath(unittest.TestCase):
    def test_send_rejects_version_query(self):
        hid.reset("app")
        with self.assertRaises(SystemExit):
            fb150_hid.send(hid.device(), bytes([0x02, 0x01]))
        self.assertEqual(hid.SENT, [])

    def test_send_query_allows_only_reads(self):
        hid.reset("app")
        h = hid.device()
        fb150_hid.send_query(h, bytes([0x02, 0x01]))
        fb150_hid.send_query(h, bytes([0x02, 0xFD]))
        self.assertEqual(opcodes(), [0x01, 0xFD])
        for bad in (bytes([0x02, 0xFA]), bytes([0x02, 0xFC]), bytes([0x0A, 0xFB] + [0] * 8),
                    bytes([0x03, 0x01, 0x00])):
            with self.assertRaises(SystemExit):
                fb150_hid.send_query(h, bad)
        self.assertEqual(opcodes(), [0x01, 0xFD])

    def test_query_script_uses_query_path(self):
        hid.reset("app")
        code, out = run_main(query, [])
        self.assertEqual(code, 0, out)
        self.assertEqual(opcodes(), [0x01])
        self.assertIn("Version:", out)

    def test_reboot_uses_query_path(self):
        hid.reset("boot")
        hid.FLASH[0x2090:0x2094] = bytes([0xFF, 0xFF, 0x00, 0x00])   # a valid word
        code, out = run_main(reboot, [])
        self.assertEqual(code, 0, out)
        self.assertEqual(opcodes()[-2:], [0x01, 0xFD])
        self.assertEqual(opcodes().count(0xFC), 1)

    def test_enable_uses_query_path(self):
        dump = make_dump()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "backup.bin")
            with open(path, "wb") as f:
                f.write(dump)
            hid.reset("boot", flash=fb150_hid.as_written(dump))
            code, out = run_main(enable, ["--image", path], ["ENABLE"])
        self.assertEqual(code, 0, out)
        self.assertEqual(opcodes().count(0xFB), 1)
        self.assertIn(0x01, opcodes())          # version query went through send_query


class AllowlistTransmitterFrame(unittest.TestCase):
    """The receive-only scripts must refuse a transmitter-test frame and send nothing."""

    def test_transmitter_frames_rejected(self):
        for module in (rx_sweep, rx_rssi_test):
            for frame in ([0x02, 0x0A], [0x06, 0x0A, 0, 0, 0, 0]):
                hid.reset("app")
                with self.assertRaises(module.Abort) as cm:
                    module.send(hid.device(), list(frame))
                self.assertIn("allowlist", str(cm.exception))
                self.assertEqual(hid.SENT, [], module.__name__)


class LogFileSafety(unittest.TestCase):
    """--log creates a new file; an existing one stops the script before any device access."""

    CASES = ((rx_sweep, ["--channels", "19", "--samples", "2", "--short"]),
             (rx_rssi_test, ["19"]))

    def test_existing_log_is_refused(self):
        for module, argv in self.CASES:
            hid.reset("app")
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "run.log")
                with open(path, "w") as f:
                    f.write("keep")
                code, out = run_main(module, argv + ["--log", path])
                with open(path) as f:
                    self.assertEqual(f.read(), "keep")
            self.assertNotEqual(code, 0, out)
            self.assertIn("already exists", out)
            self.assertEqual(hid.SENT, [], module.__name__)

    def test_new_log_is_written(self):
        for module, argv in self.CASES:
            hid.reset("app")
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "run.log")
                code, out = run_main(module, argv + ["--log", path])
                self.assertEqual(code, 0, out)
                with open(path) as f:
                    self.assertIn("Summary", f.read())

    def test_csv_and_log_same_path_refused(self):
        hid.reset("app")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "same.out")
            code, out = run_main(rx_sweep, ["--channels", "19", "--csv", path, "--log", path])
            self.assertFalse(os.path.exists(path))
        self.assertNotEqual(code, 0, out)
        self.assertIn("different files", out)
        self.assertEqual(hid.SENT, [])

    def test_existing_csv_is_refused_before_device_access(self):
        hid.reset("app")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "s.csv")
            with open(path, "w") as f:
                f.write("keep")
            code, out = run_main(rx_sweep, ["--channels", "19", "--csv", path])
        self.assertNotEqual(code, 0, out)
        self.assertEqual(hid.SENT, [])


@unittest.skipIf(os.name == "nt", "POSIX file modes")
class DumpFileMode(unittest.TestCase):
    """Files with firmware content are new files, mode 0600, never overwritten."""

    def test_boot_dump_file_is_private(self):
        hid.reset("boot")
        with tempfile.TemporaryDirectory() as td:
            code, out = run_main(boot_dump, [td, "2000", "20FF"])
            self.assertEqual(code, 0, out)
            path = os.path.join(td, "fb150_flash_02000-020FF.bin")
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            hid.reset("boot")
            code, out = run_main(boot_dump, [td, "2000", "20FF"])
            self.assertNotEqual(code, 0)
            self.assertIn("already exists", out)
            self.assertEqual(hid.SENT, [])

    def test_image_out_is_private(self):
        dump = make_dump()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "backup.bin")
            with open(path, "wb") as f:
                f.write(dump)
            target = os.path.join(td, "target.bin")
            hid.reset("boot")
            code, out = run_main(write_restore, [path, "--image-out", target])
            self.assertEqual(code, 0, out)
            self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)
            hid.reset("boot")
            code, out = run_main(write_restore, [path, "--image-out", target])
            self.assertNotEqual(code, 0)
            self.assertIn("already exists", out)
            self.assertNotIn(0xF9, opcodes())


class ControlInterface(unittest.TestCase):
    """Choosing interface 1. macOS reports usage page 0xFF0A; Linux libusb reports 0 everywhere."""

    def test_macos_pages_strict_match(self):
        hid.reset("app")
        c, fallback = fb150_hid.control_candidates(hid.enumerate())
        self.assertEqual([d["path"] for d in c], [b"stub1"])
        self.assertFalse(fallback)

    def test_linux_libusb_falls_back_to_interface_1(self):
        hid.reset("app")
        hid.USAGE_PAGES[:] = [0, 0]
        c, fallback = fb150_hid.control_candidates(hid.enumerate())
        self.assertEqual([d["path"] for d in c], [b"stub1"])
        self.assertTrue(fallback)

    def test_missing_usage_page_key_falls_back(self):
        devs = [{"vendor_id": 0x2687, "product_id": 0xFB01, "interface_number": i, "path": b"p%d" % i}
                for i in (0, 1)]
        c, fallback = fb150_hid.control_candidates(devs)
        self.assertEqual([d["path"] for d in c], [b"p1"])
        self.assertTrue(fallback)

    def test_no_fallback_when_any_page_is_reported(self):
        hid.reset("app")
        hid.USAGE_PAGES[:] = [0xFF00, 0]
        code, out = run_main(query, [])
        self.assertNotEqual(code, 0)
        self.assertIn("found 0", out)
        self.assertEqual(hid.SENT, [])

    def test_two_dongles_without_pages_abort(self):
        devs = [{"vendor_id": 0x2687, "product_id": 0xFB01, "interface_number": 1, "usage_page": 0,
                 "path": b"3-%d:1.1" % n} for n in (1, 2)]
        c, fallback = fb150_hid.control_candidates(devs)
        self.assertEqual(len(c), 2)

    def test_query_on_linux(self):
        hid.reset("app")
        hid.USAGE_PAGES[:] = [0, 0]
        code, out = run_main(query, [])
        self.assertEqual(code, 0, out)
        self.assertEqual(opcodes(), [0x01])
        self.assertIn("using interface 1", out)

    def test_rx_sweep_on_linux_ends_every_test(self):
        hid.reset("app")
        hid.USAGE_PAGES[:] = [0, 0]
        code, out = run_main(rx_sweep, ["--channels", "19", "--samples", "3", "--short"])
        self.assertEqual(code, 0, out)
        self.assertEqual(opcodes().count(0x0B), opcodes().count(0x0C))
        self.assertFalse(hid.STATE["test"])

    def test_rx_rssi_test_on_linux_ends_test(self):
        hid.reset("app")
        hid.USAGE_PAGES[:] = [0, 0]
        code, out = run_main(rx_rssi_test, ["19"])
        self.assertEqual(code, 0, out)
        self.assertEqual(opcodes().count(0x0B), opcodes().count(0x0C))


if __name__ == "__main__":
    unittest.main()
