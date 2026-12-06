"""Offline stand-in for hidapi's `hid` module. It never touches any device.

It keeps a simulated flash (0x20000 bytes) and answers the few opcodes the toolkit uses.
Every frame written is recorded in `SENT`. Tests configure it through module attributes
and call `reset()` first."""
STUB = True
ACK = [0x02, 0xFE]
NAK = [0x02, 0xFF]

SENT = []              # every frame written, as a list of bytes (without the report ID)
FLASH = bytearray()    # simulated flash
STATE = {}
USAGE_PAGES = [0xFF00, 0xFF0A]   # reported usage page of interface 0 and 1 (macOS values)


def reset(mode="app", flash=None, bad_len=False, interrupt_rssi=(), stop_after_writes=None):
    """mode: "app" (application firmware) or "boot" (bootloader 0.8).
    flash: bytes placed at 0x2000. bad_len: READ_FLASH replies carry a wrong length byte.
    interrupt_rssi: numbers (from 1) of read() calls that would return an RSSI reply while the
    receiver test is active; these raise KeyboardInterrupt instead (the reply stays queued).
    stop_after_writes: WRITE_FLASH packets after the first K are answered with NAK and not
    applied (simulates an interrupted write_restore.py)."""
    del SENT[:]
    FLASH[:] = b"\xff" * 0x20000
    if flash is not None:
        FLASH[0x2000:0x2000 + len(flash)] = flash
    USAGE_PAGES[:] = [0xFF00, 0xFF0A]
    STATE.clear()
    STATE.update(mode=mode, bad_len=bad_len, interrupt_rssi=set(interrupt_rssi),
                 test=False, rssi_reads=0, stop_after_writes=stop_after_writes, writes=0)


def sent_opcodes():
    return [f[1] for f in SENT]


def enumerate_pages():
    return list(zip((0, 1), USAGE_PAGES))


def enumerate(vid=0, pid=0):
    res = [{"vendor_id": 0x2687, "product_id": 0xFB01, "interface_number": i,
            "usage_page": up, "usage": 1, "path": b"stub%d" % i, "product_string": "Stub"}
           for i, up in enumerate_pages()]
    return [d for d in res if (not vid or d["vendor_id"] == vid)
            and (not pid or d["product_id"] == pid)]


class device:
    def __init__(self):
        self.q = []

    def open_path(self, path):
        pass

    def close(self):
        pass

    def _reply(self, fr):
        self.q.append(list(fr) + [0] * (32 - len(fr)))

    def write(self, data):
        fr = list(data[1:1 + data[1]])
        SENT.append(fr)
        op = fr[1]
        if STATE["mode"] == "app":
            if op == 0x01:
                self._reply([0x16, 0x08, 2, 5] + [0] * 18)
            elif op == 0x10:
                self._reply([0x03, 0x09, 0x80])
            elif op == 0x0B:
                STATE["test"] = True
                self._reply(ACK)
            elif op == 0x0C:
                STATE["test"] = False
                self._reply(ACK)
            else:
                self._reply([0x04, 0xFF, 0x02, 0x30])
            return 32
        if op == 0xFD:
            self._reply([0x04, 0xFD, 0x00, 0x08])
        elif op == 0xF8:
            n = int.from_bytes(bytes(fr[2:4]), "little")
            a = int.from_bytes(bytes(fr[4:8]), "little")
            ln = 0x21 if STATE["bad_len"] else 0x20      # real bootloader: length byte always 0x20
            self._reply([ln, 0xFC] + fr[2:8] + list(FLASH[a:a + 4 * n]))
        elif op == 0xFA:
            FLASH[0x2000:0x1E800] = b"\xff" * (0x1E800 - 0x2000)
            self._reply(ACK)
        elif op == 0xF9:
            STATE["writes"] += 1
            if STATE["stop_after_writes"] is not None and STATE["writes"] > STATE["stop_after_writes"]:
                self._reply(NAK)
                return 32
            n = int.from_bytes(bytes(fr[2:4]), "little")
            a = int.from_bytes(bytes(fr[4:8]), "little")
            FLASH[a:a + 4 * n] = bytes(fr[8:8 + 4 * n])
            self._reply(ACK)
        elif op == 0xFB:
            FLASH[0x2090:0x2094] = b"\xff\xff\x00\x00"     # becomes a valid word
            self._reply(ACK)
        elif op == 0xFC:
            STATE["mode"] = "app"
            self._reply(ACK)
        else:
            self._reply(NAK)
        return 32

    def read(self, n, timeout=0):
        if timeout == 0:
            raise RuntimeError("read() with timeout 0 would block in real hidapi")
        if STATE["test"] and self.q and self.q[0][:2] == [0x03, 0x09]:
            STATE["rssi_reads"] += 1
            if STATE["rssi_reads"] in STATE["interrupt_rssi"]:
                raise KeyboardInterrupt
        return self.q.pop(0) if self.q else []
