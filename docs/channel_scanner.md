# 2.4 GHz channel scanner with the stock firmware

The stock Fitbit firmware (app 2.5) contains Bluetooth Direct Test Mode (DTM)
commands. Combined with READ_RSSI they turn the dongle into a simple 40-channel
receive-level scanner. **No flashing is needed, and nothing is transmitted.**

## How it works

For each channel `k`:

1. `04 0B 00 k`: start the DTM receiver test on channel `k`. Reply `02 FE`.
2. Wait briefly (`--settle-ms`, default 20 ms).
3. `02 10`: READ_RSSI, N times. Reply `03 09 <raw>`.
4. `03 0C 00`: TEST_END (type 0). Reply `02 FE`.

- **Verified:** while the receiver test runs, READ_RSSI returns changing raw
  values. In idle state it returns `0x80` (invalid).
- **Mapping:** channel `k` = `2402 + 2*k` MHz (DTM numbering, 0-39). A load test
  is consistent with this mapping (see "Cross-check with a controlled load"); it
  is not a level calibration. The DTM channel number is **not** the BLE channel
  index: DTM channels 0, 12 and 39 are the BLE
  advertising channels 37, 38 and 39. The firmware clamps `k >= 40` to 39.
- **Unknown:** the dBm offset of the raw value. Read the values as relative
  levels only.
- Remember: every test command answers ACK, even when it did not start (see
  [protocol.md](protocol.md)). A raw value other than `0x80` is the only sign
  that the receiver runs.

## Scripts

Both scripts send only opcodes `0x01`, `0x10`, `0x0B` (type 0) and `0x0C`
(type 0). Every frame goes through an allowlist check. They first check that app
firmware 2.5 answers, and otherwise stop before sending anything else. If a
receiver test was started, TEST_END is sent even after an error, a timeout or
Ctrl-C. Every hidapi read has a timeout greater than 0 (see
[notes/hidapi_timeout.md](notes/hidapi_timeout.md)).

`rx_sweep.py` and `rx_rssi_test.py` are English ports of scripts that ran on the
device; the ported versions themselves have not been run on the device yet.

```
python scripts/rx_rssi_test.py 19            # single channel, 10 readings
python scripts/rx_sweep.py                   # channels 0-39, 5 samples each
python scripts/rx_sweep.py --samples 50 --csv sweep.csv --log sweep.log
python scripts/rx_sweep.py --channels 5,17,30 --runs 3 --short
```

`rx_sweep.py` options:

| Option | Default | Meaning |
|---|---|---|
| `--channels` | `0-39` | list or ranges, e.g. `0-39` or `17,19,21` |
| `--samples` | 5 | READ_RSSI calls per channel (1-50) |
| `--settle-ms` | 20 | wait after TEST_RECEIVER (0-1000) |
| `--runs` | 1 | repetitions of the whole list (1-20) |
| `--drain-ms` | 2 | timeout of the read that clears old reports (1-50 ms, never 0, see [notes/hidapi_timeout.md](notes/hidapi_timeout.md)); the drain runs three times per channel: before TEST_RECEIVER (`0B`), before the first sample and before TEST_END (`0C`); it discards at most 64 reports, then the sweep aborts |
| `--sample-us` | 0 | pause between two samples of a channel (0-1000000 us) |
| `--scale` | `14-40` | raw value range of the text bars |
| `--short` | off | no per-channel line, summary only |
| `--label` | none | free text, written to the summary and CSV |
| `--verbose` | off | print every OUT/IN frame |
| `--csv`, `--log` | none | CSV with all samples, log file; both are created as new files |

After an unexpected reply the script drains once to resynchronise. More than
three unexpected replies within one channel abort the sweep (TEST_END is still
sent). The CSV is created after the device was selected and flushed after every
row, so an aborted run keeps all samples measured so far. An existing CSV or log
file is never overwritten or appended to; the script stops with an error before
it accesses the device. `rx_rssi_test.py` has no CSV, only the optional `--log`
file, which is flushed per line. The summary also prints the achieved sample
rate.

The summary lists for each channel the number of samples, valid and invalid
values, min, max, median, mean, 90th percentile and a text bar.

## Example results

The example comes from one dongle indoors, with no controlled signal source. The first run used an earlier version of
`rx_sweep.py` with a different output format; the measured values are
unaffected.

**Run 1** (channels 0-39, 5 samples each):

- 8.3 s in total (about 205 ms per channel), all 200 values valid, 40x TEST_END
  with ACK. Afterwards idle `0x80` and app 2.5.
- Raw values almost flat: median 16-19 on all channels, single spikes (channel 7:
  29).

**Run 2** (`--samples 50`):

- 54 s in total (about 1.36 s per channel). Most of this was the 20 ms drain
  before every command; later versions drain three times per channel (before `0B`, before the first sample, before `0C`) with 2 ms.
- Median 16-18. The lower band (2402-2412 MHz) has median 18, the upper band
  16-17.
- Outliers >= 22 appear only 1-2 times out of 50 per channel. They cluster
  between 2402 and 2426 MHz (among them 2402/2426/2480 MHz, the BLE advertising
  channels, with maxima 39/49/42). Single hits at 2438 and 2462 MHz, near the
  centres of Wi-Fi channels 6 (2437 MHz) and 11 (2462 MHz).
- **Interpretation:** this points to short radio bursts (BLE advertising, Wi-Fi
  frames), but it is **not proven**. There is no visible Wi-Fi "hill" and there
  are too few hits.

**Single channel test** (`rx_rssi_test.py 19`, before the sweeps): raw values
25-27. Why this is higher than the sweep values on the same channel is
**unclear**. The idle raw level varied between runs and setups (roughly 16-18
in one setup, 20-24 in another, and it also changed between runs on the same
setup); the cause has not been established. Compare channels within one run.

## Cross-check with a controlled load

To check the scanner against a known source, the sweep was run three times in a
row (idle, load, idle) with 4 runs of 50 samples on all 40 channels each
(`--samples 50 --runs 4`, about 360 samples/s, about 22 s per pass, all values
valid, TEST_END acknowledged every time). During the "load" pass a fast ping
(100 packets/s, 1200 bytes; `ping -i 0.01 -s 1200 -c 4000`) ran against a
2.4 GHz-only Wi-Fi client on the local network; 3993 of 4000 requests were
answered. The ping ran for the whole pass.

- **Load pass:** a plateau on channels 13-22 (2428-2446 MHz). The 90th
  percentile is 44-49, against 17-18 when idle. Values >= 22 occur in 45-90 of
  200 samples per channel (idle: 0-8). The edges are on channels 10-12 and
  23-25.
- **Idle passes before and after:** nothing unusual in that range. The rest of
  the band looks the same in all three passes.
- **Interpretation:** the plateau is about 20 MHz wide and centred near
  2437 MHz, consistent with one 20 MHz Wi-Fi channel centred near 2437 MHz
  (Wi-Fi channel 6; derived, not read from the access point).
- This is consistent with the DTM mapping **frequency = 2402 + 2*k MHz**
  (position and width match one Wi-Fi channel). It is not a level calibration;
  the **dBm offset** of the raw value stays unknown.

A first load attempt did not run the ping at all, so it showed nothing. When you
repeat this, check that the load really ran (exit code, ping statistics)
before you read the result.

## Limits and open points

- No dBm calibration. The cross-check above is consistent with position and width
  of one Wi-Fi channel; it says nothing about absolute levels.
- One channel at a time, a few readings per channel: short bursts are easily
  missed. This is not a spectrum analyser.
- The frequency mapping `2402 + 2*k` MHz is the DTM convention; the load test
  above is consistent with it.
- The idle raw level varied between runs and setups (roughly 16-18 in one setup,
  20-24 in another, and it also changed between runs on the same setup); the
  cause has not been established. Compare channels within one run.
- Rate: about 360 samples/s with `--samples 50` (2 ms drain). With fewer samples
  per channel the rate is lower, because starting, settling and ending the test
  take a fixed time per channel.
  Run 2 above used an earlier version with a 20 ms drain before every command
  (about 1.36 s per channel for 50 samples).
- Display: [spectools](https://www.kismetwireless.net/spectools/) has a simple
  network protocol that would fit 40 points of 2 MHz. However, the project has
  been inactive since 2016 and its GTK2 client is hard to build on current macOS
  (assumed from reading the code, not tried). A small Python plot is the easier
  route.

## Do not use

- TEST_TRANSMITTER (`0x0A`): it transmits, with no time limit in the code paths
  examined. It can also send a constant, unmodulated carrier, which can interfere
  with other 2.4 GHz devices nearby. The scripts do not allow it.
- Modem test types (type != 0): their TEST_END re-initialises the whole link
  layer, with unclear side effects.
