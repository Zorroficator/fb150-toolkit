"""Read-only: send the version query (02 01) and decode the hardware info reply (opcode 0x08).
Layout as in galileo."""
import argparse
import hid
from fb150_hid import drain_pending, pick_control, send_query


def main():
    argparse.ArgumentParser(
        description="Read-only: send the version query (02 01) and decode the hardware info "
                    "reply. The output includes the dongle's BLE device address.").parse_args()
    dev_info = pick_control()     # exactly one control interface (interface 1), else abort
    print("Found:", dev_info["path"], "interface", dev_info.get("interface_number"))
    h = hid.device()
    h.open_path(dev_info["path"])
    try:
        drain_pending(h)
        send_query(h, bytes([0x02, 0x01]))     # CM(1), read-only query path
        for _ in range(5):
            r = h.read(32, 2000)
            if not r:
                raise SystemExit("No reply (timeout)")
            n = r[0]
            if not (2 <= n <= len(r)):
                raise SystemExit("Implausible reply length %d: %s" % (n, " ".join("%02X" % b for b in r)))
            print("Raw:", " ".join("%02X" % b for b in r[:n]))
            if r[1] == 8:
                p = r[2:n]
                if len(p) < 19:
                    raise SystemExit("Version reply too short (%d payload bytes, need 19)" % len(p))
                le = lambda b: int.from_bytes(bytes(b), "little")
                print("Version:            %d.%d" % (p[0], p[1]))
                print("Address (6 bytes):  %s" % ":".join("%02X" % b for b in reversed(p[2:8])))
                print("flashEraseTime:     %d" % le(p[8:10]))
                print("firmwareStart:      0x%X" % le(p[10:14]))
                print("firmwareEnd:        0x%X" % le(p[14:18]))
                print("ccIC:               %d" % p[18])
                print("Rest:               %s" % " ".join("%02X" % b for b in p[19:]))
                break
    finally:
        h.close()


if __name__ == "__main__":
    main()
