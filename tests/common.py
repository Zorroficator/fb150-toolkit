"""Test helpers: puts the hidapi stub and scripts/ on sys.path and runs script mains in-process."""
import contextlib
import io
import os
import sys
import unittest.mock as mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)            # the stub `hid.py` must win over a real hidapi
import hid  # noqa: E402

if not getattr(hid, "STUB", False):
    raise RuntimeError("the real hidapi was imported - tests must only use the stub")

import fb150_hid  # noqa: E402

IMAGE_SIZE = fb150_hid.IMAGE_SIZE
VOFF = fb150_hid.VALIDITY_OFF


def make_dump():
    """A synthetic backup: no real firmware, validity word 00 00 00 00, some FF runs."""
    img = bytearray((i * 7 + 3) % 251 for i in range(IMAGE_SIZE))
    img[0x1000:0x1400] = b"\xff" * 0x400
    img[VOFF:VOFF + 4] = b"\x00\x00\x00\x00"
    return bytes(img)


def run_main(module, argv=(), answers=()):
    """Run module.main() with patched argv/input/sleep. Returns (exit code, stdout)."""
    out = io.StringIO()
    code = 0
    with mock.patch.object(sys, "argv", [module.__name__ + ".py"] + list(argv)), \
            mock.patch("builtins.input", side_effect=list(answers)), \
            mock.patch("time.sleep"), contextlib.redirect_stdout(out):
        try:
            module.main()
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            if isinstance(e.code, str):
                out.write(e.code + "\n")
    return code, out.getvalue()
