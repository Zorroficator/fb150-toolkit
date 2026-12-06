#!/usr/bin/env python3
"""Radio Watch: always-on 2.4 GHz monitor for the Fitbit FB150 dongle on a Linux box (tested on a Raspberry Pi 5).

Three collectors feed one in-memory state, served read-only over HTTP:
  * FB150 dongle (stock app fw 2.5) over /dev/hidraw: DTM receiver test + READ_RSSI sweeps,
    about one 40-channel row per second. Listen-only. Sends ONLY 02 01, 04 0B 00 k, 02 10, 03 0C 00.
  * Host Wi-Fi (iw, passive scan) every 60 s: network names, channels and dBm. Also fits the
    raw-to-dBm offset from networks between -90 and -50 dBm (stronger ones saturate the dongle).
  * Host Bluetooth (bluetoothctl) every 60 s: counts devices; names only those in known.json or paired.

Writes per-minute busy % per channel and an event log under DATA_DIR. Python stdlib only.

Settings (environment): RW_DATA (data dir), RW_BIND, RW_PORT, RW_WLAN (Wi-Fi interface, default wlan0).
"""
import collections, datetime, glob, json, os, re, select, signal, statistics, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("RW_DATA", "/var/lib/radiowatch")
BIND = os.environ.get("RW_BIND", "0.0.0.0")
PORT = int(os.environ.get("RW_PORT", "8650"))
WLAN = os.environ.get("RW_WLAN", "wlan0")
SAMPLES = 8              # RSSI readings per channel per sweep
SETTLE = 0.004           # s after starting the receiver test
DEFAULT_OFFSET = -94     # dBm = raw + offset; community value for the CC2540 dongle, until fitted
WF_ROWS = 300            # waterfall rows kept for new viewers (~5 min)
N = 40

os.makedirs(DATA_DIR, exist_ok=True)
lock = threading.RLock()
cond = threading.Condition(lock)
STOP = threading.Event()


def mhz(k):
    return 2402 + 2 * k


def wifi_ch(freq):
    return 14 if freq == 2484 else (freq - 2407) // 5


def now_iso():
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def load_json(name, default):
    for p in (os.path.join(DATA_DIR, name), os.path.join(HERE, name)):
        try:
            with open(p) as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    return default


def save_json(name, obj):
    p = os.path.join(DATA_DIR, name)
    with open(p + ".tmp", "w") as f:
        json.dump(obj, f)
    os.replace(p + ".tmp", p)


KNOWN = load_json("known.json", {"wifi": {}, "ble": {}})
CAL = load_json("calibration.json", {"pairs": []})
SEEN_NETS = set(load_json("seen_networks.json", []))

S = {
    "seq": 0, "started": time.time(), "dongle": "starting", "dongle_err": "",
    "row": [0] * N, "busy": [0.0] * N, "floor": 24.0,
    "wf": collections.deque(maxlen=WF_ROWS),
    "maxhold": collections.deque(maxlen=60),        # last 60 rows, for calibration
    "wifi": [], "wifi_at": 0, "ble_known": [], "ble_unknown": 0, "ble_at": 0, "ble_err": "",
    "events": collections.deque(maxlen=200),
    "hours": [None] * 24, "hours_day": "", "hsum": [0.0] * 24, "hcnt": [0] * 24,
    "mw_on": None, "mw_rows": 0, "mw_quiet": 0,
    "rate": 0.0,
}


def offset():
    p = [x for x in CAL.get("pairs", []) if isinstance(x, (int, float))]
    return (round(statistics.median(p)), "fitted", len(p)) if len(p) >= 3 else (DEFAULT_OFFSET, "default", len(p))


def event(kind, text):
    e = {"t": now_iso(), "kind": kind, "text": text}
    with lock:
        S["events"].appendleft(e)
    try:
        with open(os.path.join(DATA_DIR, "events-%s.jsonl" % e["t"][:10]), "a") as f:
            f.write(json.dumps(e) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- FB150 dongle
class Dongle:
    def __init__(self):
        hits = [p for p in glob.glob("/sys/class/hidraw/hidraw*")
                if "2687:FB01" in os.path.realpath(p + "/device").upper()
                and os.path.realpath(p + "/device").split("/")[-2].endswith(":1.1")]
        if len(hits) != 1:
            raise RuntimeError("FB150 control interface not found (%d matches)" % len(hits))
        self.fd = os.open("/dev/" + os.path.basename(hits[0]), os.O_RDWR)
        self.active = False
        while select.select([self.fd], [], [], 0.1)[0]:
            os.read(self.fd, 64)
        v = self.txrx(b"\x02\x01")
        if list(v[:4]) != [0x16, 0x08, 0x02, 0x05]:
            raise RuntimeError("unexpected firmware reply %s" % v.hex(" "))

    @staticmethod
    def allowed(f):
        return (f in (b"\x02\x01", b"\x02\x10", b"\x03\x0c\x00")
                or (len(f) == 4 and f[:3] == b"\x04\x0b\x00" and f[3] < N))

    def txrx(self, frame, timeout=1.0):
        if not self.allowed(frame):
            raise RuntimeError("refusing frame %s" % frame.hex(" "))
        os.write(self.fd, b"\x00" + frame + bytes(32 - len(frame)))
        if not select.select([self.fd], [], [], timeout)[0]:
            raise RuntimeError("dongle timeout after %s" % frame.hex(" "))
        r = os.read(self.fd, 64)
        return r[: r[0]] if 2 <= r[0] <= len(r) else r

    def sweep(self):
        row_max, row_busy = [], []
        floor = S["floor"]
        for k in range(N):
            if STOP.is_set():
                raise SystemExit("stopping")
            self.active = True
            self.txrx(bytes([0x04, 0x0B, 0x00, k]))
            time.sleep(SETTLE)
            vals = []
            for _ in range(SAMPLES):
                r = self.txrx(b"\x02\x10")
                if len(r) == 3 and r[1] == 0x09 and r[2] != 0x80:
                    vals.append(r[2])
            self.txrx(b"\x03\x0c\x00")
            self.active = False
            row_max.append(max(vals) if vals else 0)
            row_busy.append(sum(v > floor + 6 for v in vals) / max(1, len(vals)))
        return row_max, row_busy

    def close(self):
        try:
            if self.active:
                os.write(self.fd, b"\x00\x03\x0c\x00" + bytes(29))
        finally:
            os.close(self.fd)


def detect_microwave(row, floor):
    hot = sum(1 for k in range(20, N) if row[k] > floor + 8)
    if hot >= 8:
        S["mw_rows"] += 1
        S["mw_quiet"] = 0
        if S["mw_on"] is None and S["mw_rows"] >= 3:
            S["mw_on"] = time.time()
            event("microwave", "Microwave on, probably. Wide pulsing energy at 2442-2480 MHz")
    else:
        S["mw_rows"] = 0
        if S["mw_on"] is not None:
            S["mw_quiet"] += 1
            if S["mw_quiet"] >= 5:
                d = int(time.time() - S["mw_on"])
                S["mw_on"] = None
                event("microwave", "Microwave off after %d min %02d s" % (d // 60, d % 60))


def dongle_loop():
    minute = {"start": time.time(), "busy": [0.0] * N, "peak": [0] * N, "rows": 0, "means": [[] for _ in range(N)]}
    backoff = 2
    while True:
        try:
            d = Dongle()
        except Exception as e:  # noqa: BLE001
            with lock:
                S["dongle"], S["dongle_err"] = "offline", str(e)
            time.sleep(backoff)
            backoff = min(60, backoff * 2)
            continue
        with lock:
            S["dongle"], S["dongle_err"] = "live", ""
        backoff = 2
        try:
            while not STOP.is_set():
                t = time.time()
                row, busy = d.sweep()
                dt = time.time() - t
                with cond:
                    S["seq"] += 1
                    S["row"] = row
                    S["busy"] = [b * 0.03 + o * 0.97 for b, o in zip(busy, S["busy"])]
                    S["wf"].append(row)
                    S["maxhold"].append(row)
                    S["rate"] = round(N * SAMPLES / dt)
                    detect_microwave(row, S["floor"])
                    cond.notify_all()
                for k in range(N):
                    minute["busy"][k] += busy[k]
                    minute["peak"][k] = max(minute["peak"][k], row[k])
                    minute["means"][k].append(row[k])
                minute["rows"] += 1
                if time.time() - minute["start"] >= 60 and minute["rows"]:
                    flush_minute(minute)
                    minute = {"start": time.time(), "busy": [0.0] * N, "peak": [0] * N, "rows": 0, "means": [[] for _ in range(N)]}
        except SystemExit:
            pass
        except Exception as e:  # noqa: BLE001
            with lock:
                S["dongle"], S["dongle_err"] = "reconnecting", str(e)
            event("system", "Dongle connection lost (%s). Reconnecting" % e)
        finally:
            try:
                d.close()
            except Exception:  # noqa: BLE001
                pass
        if STOP.is_set():
            return
        time.sleep(2)


def flush_minute(m):
    save_waterfall()
    busy = [round(100 * b / m["rows"], 1) for b in m["busy"]]
    meds = sorted(statistics.median(v) for v in m["means"] if v)
    with lock:
        if meds:
            S["floor"] = float(meds[len(meds) // 4])
        band = round(sum(busy) / N, 2)
        day = time.strftime("%Y-%m-%d")
        if S["hours_day"] != day:
            S["hours"], S["hours_day"] = [None] * 24, day
            S["hsum"], S["hcnt"] = [0.0] * 24, [0] * 24
        h = time.localtime().tm_hour
        S["hsum"][h] += band
        S["hcnt"][h] += 1
        S["hours"][h] = round(S["hsum"][h] / S["hcnt"][h], 2)
    path = os.path.join(DATA_DIR, "minutes-%s.csv" % time.strftime("%Y-%m-%d"))
    new = not os.path.exists(path)
    with open(path, "a") as f:
        if new:
            f.write("time,floor,band_busy," + ",".join("busy_%d" % mhz(k) for k in range(N)) + ","
                    + ",".join("peak_%d" % mhz(k) for k in range(N)) + "\n")
        f.write("%s,%s,%s,%s,%s\n" % (now_iso(), S["floor"], band, ",".join(map(str, busy)), ",".join(map(str, m["peak"]))))


def load_events():
    days = [time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * i)) for i in (1, 0)]
    for day in days:
        try:
            with open(os.path.join(DATA_DIR, "events-%s.jsonl" % day)) as f:
                for line in f:
                    try:
                        S["events"].appendleft(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass


WF_FILE = os.path.join(DATA_DIR, "waterfall.json")


def save_waterfall():
    try:
        with lock:
            d = {"t": time.time(), "rows": list(S["wf"])}
        with open(WF_FILE + ".tmp", "w") as f:
            json.dump(d, f)
        os.replace(WF_FILE + ".tmp", WF_FILE)
    except OSError:
        pass


def load_waterfall():
    try:
        with open(WF_FILE) as f:
            d = json.load(f)
        if time.time() - d["t"] < 900:
            S["wf"].extend(d["rows"][-WF_ROWS:])
    except (OSError, ValueError, KeyError):
        pass


def history(hours):
    """Per-minute peak per channel and band busy % from the minute CSVs, oldest first."""
    since = time.time() - hours * 3600
    out = []
    days = sorted({time.strftime("%Y-%m-%d", time.localtime(since + 86400 * i)) for i in range(int(hours // 24) + 2)
                   if since + 86400 * i <= time.time() + 86400})
    for day in days:
        try:
            with open(os.path.join(DATA_DIR, "minutes-%s.csv" % day)) as f:
                next(f)
                for line in f:
                    p = line.rstrip().split(",")
                    if len(p) != 3 + 2 * N:
                        continue
                    t = time.mktime(time.strptime(p[0], "%Y-%m-%dT%H:%M:%S"))
                    if t >= since:
                        out.append([p[0], float(p[2])] + [int(float(x)) for x in p[3 + N:]])
        except (OSError, StopIteration, ValueError):
            pass
    return out


def load_today_hours():
    path = os.path.join(DATA_DIR, "minutes-%s.csv" % time.strftime("%Y-%m-%d"))
    acc = collections.defaultdict(list)
    try:
        with open(path) as f:
            next(f)
            for line in f:
                p = line.split(",")
                acc[int(p[0][11:13])].append(float(p[2]))
    except (OSError, StopIteration, ValueError, IndexError):
        pass
    S["hours_day"] = time.strftime("%Y-%m-%d")
    for h, v in acc.items():
        S["hsum"][h], S["hcnt"][h] = sum(v), len(v)
        S["hours"][h] = round(sum(v) / len(v), 2)


# ---------------------------------------------------------------- Wi-Fi (host's own radio)
BSS_RE = re.compile(r"^BSS ([0-9a-f:]{17})")


def wifi_scan():
    subprocess.run(["/usr/sbin/ip", "link", "set", WLAN, "up"], capture_output=True)
    out = subprocess.run(["/usr/sbin/iw", "dev", WLAN, "scan", "passive"], capture_output=True, text=True, timeout=30).stdout
    nets, cur = [], None
    for line in out.splitlines():
        m = BSS_RE.match(line)
        if m:
            cur = {"bssid": m.group(1), "freq": 0, "dbm": None, "ssid": ""}
            nets.append(cur)
        elif cur is not None:
            s = line.strip()
            if s.startswith("freq:"):
                cur["freq"] = int(float(s.split()[1]))
            elif s.startswith("signal:"):
                cur["dbm"] = round(float(s.split()[1]))
            elif s.startswith("SSID:"):
                cur["ssid"] = s[5:].strip()
    return [n for n in nets if 2400 <= n["freq"] <= 2500 and n["dbm"] is not None]


def wifi_loop():
    while True:
        try:
            nets = wifi_scan()
            label = KNOWN.get("wifi", {})
            out = []
            for n in nets:
                ch = wifi_ch(n["freq"])
                name = label.get(n["ssid"]) or (n["ssid"] or "Hidden network")
                out.append({"name": name, "ssid": n["ssid"], "ch": ch, "freq": n["freq"], "dbm": n["dbm"],
                            "known": n["ssid"] in label})
                key = "%s|%d" % (n["ssid"], ch)
                if key not in SEEN_NETS:
                    SEEN_NETS.add(key)
                    if len(SEEN_NETS) > 1 or S["wifi_at"]:
                        event("wifi", "New network %s on Wi-Fi %d, %d dBm. First time seen" % (name, ch, n["dbm"]))
                    save_json("seen_networks.json", sorted(SEEN_NETS))
                if -90 <= n["dbm"] <= -50:
                    with lock:
                        rows = list(S["maxhold"])
                    if rows:
                        ks = [k for k in range(N) if abs(mhz(k) - n["freq"]) <= 3]
                        raw = max(r[k] for r in rows for k in ks)
                        if raw > S["floor"] + 6:
                            CAL["pairs"] = (CAL.get("pairs", []) + [n["dbm"] - raw])[-50:]
                            save_json("calibration.json", CAL)
            out.sort(key=lambda x: -x["dbm"])
            with lock:
                S["wifi"], S["wifi_at"] = out, time.time()
        except Exception as e:  # noqa: BLE001
            event("system", "Wi-Fi scan failed: %s" % e)
        time.sleep(60)


# ---------------------------------------------------------------- Bluetooth LE (host's own radio)
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x01|\x02")
DEV_RE = re.compile(r"Device ([0-9A-F:]{17})(?: (.*))?")
RSSI_RE = re.compile(r"Device ([0-9A-F:]{17}) RSSI: (?:0x[0-9a-f]+ )?\(?(-?\d+)\)?")


def ble_loop():
    present = {}
    while True:
        try:
            subprocess.run(["bluetoothctl", "power", "on"], capture_output=True, timeout=10)
            paired = subprocess.run(["bluetoothctl", "devices", "Paired"], capture_output=True, text=True, timeout=10).stdout
            paired_names = {}
            for line in ANSI.sub("", paired).splitlines():
                m = DEV_RE.search(line)
                if m:
                    paired_names[m.group(1)] = m.group(2) or m.group(1)
            out = subprocess.run(["bluetoothctl", "--timeout", "10", "scan", "on"], capture_output=True, text=True, timeout=30).stdout
            seen, names = {}, {}
            for line in ANSI.sub("", out).splitlines():
                r = RSSI_RE.search(line)
                if r:
                    seen[r.group(1)] = int(r.group(2))
                    continue
                m = DEV_RE.search(line)
                if m and "[NEW]" in line:
                    seen.setdefault(m.group(1), None)
                    if m.group(2) and not re.fullmatch(r"[0-9A-F-]{17}", m.group(2)):
                        names[m.group(1)] = m.group(2)
            for addr in list(seen)[:60]:
                info = ANSI.sub("", subprocess.run(["bluetoothctl", "info", addr], capture_output=True, text=True, timeout=5).stdout)
                nm = re.search(r"^\s*Name: (.+)$", info, re.M)
                rs = re.search(r"RSSI: (?:0x[0-9a-f]+ )?\(?(-?\d+)\)?", info)
                if nm:
                    names[addr] = nm.group(1).strip()
                if rs:
                    seen[addr] = int(rs.group(1))
            kb = KNOWN.get("ble", {})
            known, unknown = [], 0
            for addr, rssi in seen.items():
                label = kb.get(addr) or kb.get("name:" + names.get(addr, "")) or paired_names.get(addr)
                if label:
                    known.append({"name": label, "dbm": rssi})
                else:
                    unknown += 1
            now_known = {k["name"] for k in known}
            for n in now_known - set(present):
                event("ble", "%s nearby" % n)
            for n in set(present) - now_known:
                if time.time() - present[n] > 300:
                    event("ble", "%s out of range" % n)
            for n in now_known:
                present[n] = time.time()
            for n in [n for n in present if time.time() - present[n] > 300]:
                present.pop(n)
            with lock:
                S["ble_known"], S["ble_unknown"], S["ble_at"], S["ble_err"] = known, unknown, time.time(), ""
        except Exception as e:  # noqa: BLE001
            with lock:
                S["ble_err"] = str(e)
        time.sleep(50)


# ---------------------------------------------------------------- HTTP
def who():
    """Transmitters for the 'on air' list: Wi-Fi networks, known BLE, microwave, unexplained energy."""
    off = offset()[0]
    items = []
    covered = set()
    for n in S["wifi"]:
        ks = [k for k in range(N) if abs(mhz(k) - n["freq"]) <= 10]
        covered.update(ks)
        items.append({"name": n["name"], "kind": "Wi-Fi network, channel %d" % n["ch"], "lo": mhz(ks[0]) if ks else n["freq"],
                      "hi": mhz(ks[-1]) if ks else n["freq"], "dbm": n["dbm"], "src": "Wi-Fi scan", "known": n["known"],
                      "age": int(time.time() - S["wifi_at"])})
    if S["mw_on"]:
        items.append({"name": "Microwave oven", "kind": "50 Hz pulsing, wide", "lo": 2442, "hi": 2480,
                      "dbm": max(S["row"][20:]) + off, "src": "FB150 pattern", "known": True, "age": 0})
    for b in S["ble_known"]:
        items.append({"name": b["name"], "kind": "Bluetooth LE", "lo": 2402, "hi": 2480, "dbm": b["dbm"],
                      "src": "Bluetooth scan", "known": True, "age": int(time.time() - S["ble_at"])})
    # energy the dongle sees that nobody claims
    hot = [k for k in range(N) if S["busy"][k] > 0.05 and k not in covered and not (S["mw_on"] and k >= 20)]
    groups, g = [], []
    for k in hot:
        if g and k - g[-1] > 2:
            groups.append(g)
            g = []
        g.append(k)
    if g:
        groups.append(g)
    for g in groups:
        items.append({"name": "Unidentified signal", "kind": "%d%% busy" % round(100 * max(S["busy"][k] for k in g)),
                      "lo": mhz(g[0]), "hi": mhz(g[-1]), "dbm": max(S["row"][k] for k in g) + off,
                      "src": "FB150 only", "known": False, "age": 0})
    items.sort(key=lambda x: -(x["dbm"] if x["dbm"] is not None else -200))
    return items


def snapshot(full):
    off, status, npairs = offset()
    d = {"seq": S["seq"], "row": S["row"], "busy": [round(b, 3) for b in S["busy"]], "floor": S["floor"],
         "dongle": S["dongle"], "dongle_err": S["dongle_err"], "rate": S["rate"],
         "offset": off, "cal": status, "cal_pairs": npairs, "mw": S["mw_on"] is not None}
    if full:
        d.update({"who": who(), "events": list(S["events"])[:60], "hours": S["hours"], "ble_unknown": S["ble_unknown"],
                  "ble_err": S["ble_err"], "uptime": int(time.time() - S["started"]), "now": now_iso()})
    return d


class H(BaseHTTPRequestHandler):
    server_version = "RadioWatch/1"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/api/snapshot":
            with lock:
                d = snapshot(True)
                d["wf"] = list(S["wf"])
            return self.send(200, json.dumps(d).encode(), "application/json")
        if self.path.startswith("/api/history"):
            try:
                hours = max(1, min(168, int(self.path.split("hours=")[1]))) if "hours=" in self.path else 24
            except ValueError:
                hours = 24
            with lock:
                floor = S["floor"]
            body = json.dumps({"floor": floor, "offset": offset()[0], "rows": history(hours)}).encode()
            return self.send(200, body, "application/json")
        if self.path == "/api/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            last, n = -1, 0
            try:
                while True:
                    with cond:
                        cond.wait_for(lambda: S["seq"] != last, timeout=15)
                        last = S["seq"]
                        n += 1
                        d = snapshot(n % 5 == 0)
                    self.wfile.write(("data: %s\n\n" % json.dumps(d)).encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return
        self.send(404, b"not found", "text/plain")


def main():
    load_today_hours()
    load_events()
    load_waterfall()
    event("system", "Radio Watch started")
    dongle = threading.Thread(target=dongle_loop, daemon=True)
    dongle.start()
    for fn in (wifi_loop, ble_loop):
        threading.Thread(target=fn, daemon=True).start()
    srv = ThreadingHTTPServer((BIND, PORT), H)
    srv.daemon_threads = True
    def stop(*_):
        STOP.set()                 # dongle thread finishes its channel, sends TEST_END, closes
        dongle.join(timeout=3)
        save_waterfall()
        os._exit(0)
    signal.signal(signal.SIGTERM, stop)
    srv.serve_forever()


if __name__ == "__main__":
    main()
