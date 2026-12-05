# hidapi: `read(n, 0)` blocks

## What happened

The first run of `rx_rssi_test.py` hung right after printing the channel. No
frame had been sent and the dongle was unchanged. The process was stopped after
60 s.

## Cause

- The function that clears pending reports called `h.read(32, 0)`, meant as
  "return immediately if nothing is there".
- In the Python binding of hidapi (version 0.15.0 was used), `timeout_ms=0`
  means **no timeout**, i.e. a blocking `hid_read`. The docstring says: "Number
  of milliseconds until timeout (default: no timeout)".
- The dongle's application firmware never sends anything unsolicited, so the
  call waited forever.
- The review had checked the allowlist and the cleanup logic, but not the
  meaning of the library parameter. At that time there was no way to test
  without the device; the offline tests in `tests/` now cover this.

## Fix

- The drain function now uses a small positive timeout. Every `h.read()` in the
  scripts has a timeout greater than 0: 20 ms (drain in `rx_rssi_test.py`),
  `DRAIN_MS` (drain in `rx_sweep.py`, option `--drain-ms`, accepted range 1-50 ms,
  default 2 ms), 100 ms (clearing pending reports before the first command),
  200 ms (trailing read), 500 ms (observation after DESTROY), 1000 ms
  (`RX_TIMEOUT_MS`), and 2000 / 3000 ms (command replies). `fb150_hid.readall()`
  refuses a timeout <= 0.
- Draining loops stop after at most 64 pending reports and abort with a message,
  so a device that keeps sending cannot hold a script in a loop.
- In `rx_rssi_test.py`, the "TEST_END sent" flag is set only after the write
  succeeded. A separate flag ensures TEST_END is attempted only once.
- The second run finished in 3.6 s. All replies arrived in time, TEST_END was
  sent and ACKed, and the version check passed.

## Rule for hidapi scripts

- Never use `read(n, 0)` or `read(n)` without a timeout.
- For a non-blocking read use a small positive timeout or `set_nonblocking(1)`.
- In reviews, `grep 'read('` and check every call.
