# Radio Watch (contrib)

[Deutsch](README_DE.md) | English

An always-on 2.4 GHz monitor built on the channel scanner. It runs as a
service on a Linux box with the dongle plugged in and serves one web page:
a live spectrum, a waterfall (last 5 minutes or last 24 hours), a list of
who is on air, an event log and a busy-by-hour chart.

This folder is a contribution and not part of the core toolkit. It talks to
`/dev/hidraw` directly and does not use `scripts/fb150_hid.py`.

## What it sends to the dongle

Only the version query `02 01`, TEST_RECEIVER type 0 `04 0B 00 k` (k 0-39),
READ_RSSI `02 10` and TEST_END type 0 `03 0C 00`. `Dongle.allowed()` checks
every frame before it is written. Nothing is transmitted and the flash is
never touched. It ends a running receiver test on errors and on SIGTERM.
`tests/test_radiowatch.py` covers the allowlist, the framing of a full sweep
and both cleanup paths.

## Where the data comes from

- **Dongle:** one 40-channel sweep per second, 8 READ_RSSI samples per
  channel. This gives the spectrum, the waterfall and the busy %.
- **Wi-Fi:** `iw dev wlan0 scan passive` on the host, once a minute.
  Network names, channels and dBm.
- **Bluetooth LE:** `bluetoothctl scan`, once a minute. Devices are counted.
  Only the ones listed in `known.json` or paired with the host get a name.
- **Microwave oven:** a guess. Wide energy across 2442-2480 MHz for 3 sweeps
  in a row starts the event, 5 quiet sweeps end it.

## dBm values (assumed, not calibrated)

The README's "dBm offset unknown" still holds. Radio Watch starts with
`dBm = raw - 94`, a starting guess that was not measured on this dongle. Once a Wi-Fi network between -90 and -50 dBm is in range, it fits the
offset from the host's Wi-Fi readings and stores it in `calibration.json`.
Stronger networks are skipped because raw values saturate. Treat the dBm
numbers as estimates within a few dB, and the raw values as the real data.

## Requirements

- Linux with the dongle, Python 3.9+ (standard library only).
- `iw`, `iproute2` and `bluez` for the Wi-Fi and Bluetooth lists. Without them
  the dongle part still runs.
- Root, or a udev rule giving the service user `/dev/hidraw` access. `iw scan`
  also needs root.
- The service holds the dongle. Stop it before you run `rx_sweep.py` or any
  other script.

## Run it

```
sudo RW_DATA=/tmp/rw python3 contrib/radiowatch/radiowatch.py
# open http://localhost:8650/
```

| Variable | Default | Meaning |
|---|---|---|
| `RW_DATA` | `/var/lib/radiowatch` | data folder |
| `RW_BIND` | `0.0.0.0` | listen address |
| `RW_PORT` | `8650` | HTTP port |
| `RW_WLAN` | `wlan0` | Wi-Fi interface for the passive scan |

To name your own networks and devices, copy `known.example.json` to
`known.json` (next to the script or in `RW_DATA`) and edit it. Bluetooth keys
are a MAC address or `name:<advertised name>`. `known.json` is in
`.gitignore`.

## Install as a service

```
sudo install -d /opt/radiowatch /var/lib/radiowatch
sudo install -m 644 contrib/radiowatch/{radiowatch.py,index.html} /opt/radiowatch/
sudo install -m 644 contrib/radiowatch/radiowatch.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now radiowatch
```

The unit binds to 127.0.0.1. Put a reverse proxy in front, or set
`RW_BIND=0.0.0.0` and limit the port in your firewall. The page uses
relative URLs, so it also works under a sub-path such as `/radio/`.

## HTTP endpoints (read-only)

| Path | Returns |
|---|---|
| `/` | the page |
| `/api/snapshot` | current state and the 5-minute waterfall |
| `/api/stream` | server-sent events, one per sweep |
| `/api/history?hours=24` | one row per minute, up to 168 hours |

## Files written

In `RW_DATA`, about 1 MB a day: `minutes-YYYY-MM-DD.csv` (busy % and peak
per channel, one line per minute), `events-YYYY-MM-DD.jsonl`,
`waterfall.json` (restored on start if under 15 minutes old),
`calibration.json` and `seen_networks.json`. Nothing is deleted
automatically.

## Status

Verified on one dongle (app firmware 2.5) on a Raspberry Pi 5 with Debian 13,
running as a service since 2026-12-06. The microwave detection and the dBm
fit are heuristics.
