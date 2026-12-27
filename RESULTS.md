# Results

Every number here was measured. None is estimated or copied from a
datasheet. The board is **emulated**: the firmware ELF runs in Renode on a
modeled STM32F401 with an emulated BME280. Everything after the UART (the
gateway, Mosquitto, TimescaleDB and the dashboard service) ran for real on
the PC below. Read the numbers as "firmware in an emulator plus a real host
pipeline", not as numbers from a physical board.

## Setup

| | |
|---|---|
| Date | 2026-12-11, run started 18:58:08 UTC |
| Host | Intel Core i7-14650HX, 31.8 GB RAM, Windows 11 Pro |
| Containers | Docker 29.8.2 on WSL2 (kernel 6.6.87.2), 24 vCPU / 15.5 GiB given to the VM |
| Emulator | Renode nightly 1.16.1 (build 2026-05-06), pinned by image digest in `docker-compose.yml` |
| Firmware | `SAMPLE_HZ=50`, 16 MHz HSI, `-Os`, 4,580 B flash / 1,200 B RAM (linker map) |
| Load during the run | `scenario.py` changing temperature and humidity every 0.5 s through the Renode robot server; one alert raised and cleared per 2-minute cycle |
| Duration | 600 s wall clock, 30,001 readings |

## Numbers

| Metric | Result (all measured in Renode emulation) | How it was measured |
|---|---|---|
| **Sample rate (board clock)** | **49.999 Hz, Renode emulation** (30,000 intervals in 600.007 s of board time). Interval mean 20.0002 ms, min 20 ms, max 21 ms, std-dev 0.015 ms | From the firmware's own `ts_ms` stamp in each frame: (last seq − first seq) / (last ts_ms − first ts_ms). The 1 ms tick limits resolution, so a 21 ms interval is a tick boundary falling between samples, not a missed sample. |
| Frames per second arriving at the host | 50.00 fps, Renode emulation over 599.94 s | `gw_rx_ns` span of the same readings. This is reported separately because Renode's virtual time is not locked to wall-clock time. In earlier development runs it ran about 2× faster than real time. |
| **p95 end-to-end latency** | **3.02 ms, Renode emulation** (p50 2.28 ms, p99 23.98 ms, max 984.7 ms, mean 3.47 ms; n = 30,001) | From the gateway reading the frame's last byte (`gw_rx_ns`) to a WebSocket client receiving the reading. The reading is pushed only after the TimescaleDB commit, so the path covers gateway CRC check → MQTT publish → Mosquitto → backend validation → batch `COPY` + commit → WebSocket. Both timestamps come from the same host clock, because all containers share the WSL2 kernel. **The emulated UART hop is not included**, since it is a TCP socket with no baud-rate delay. |
| Gateway → DB commit latency | p95 0.53 ms, Renode emulation (p50 0.39 ms, p99 21.91 ms) | `ingest_ns − gw_rx_ns`, with `ingest_ns` stamped just before the batch commit. |
| **Packet loss** | **0 %, Renode emulation**: 0 of 30,001 frames (seq 1,869 to 31,869) missing; 0 duplicates | Sequence numbers received at the WebSocket client against the full first-to-last range. Loss at any stage (UART, CRC failure, MQTT QoS 0, DB error, WebSocket) would show as a gap. |
| CRC / framing errors | Renode emulation: 0 CRC errors, 0 bad lengths, 0 bytes skipped | Gateway counters over the run (`/api/status`, before vs after). |
| Firmware-side drops | 0, Renode emulation | `fw_dropped` field: 0 at the start and the end of the run. |
| Backend rejects | 0 | Messages that failed validation, from the backend counter. |
| **Current draw** | **Not measured** | Renode does not model power, and there is no physical board. No real-hardware figure is claimed anywhere in this repo. |
| **Test count** | **79 tests, all passing** | 17 C unit tests (`firmware/test`, ASan + UBSan) + 20 gateway pytest + 36 backend unit pytest + 1 backend integration test (real Mosquitto + TimescaleDB) + 4 Robot Framework tests run headless in Renode (`renode/tests/sensor_node.robot`) + 1 Renode socket smoke test (`tools/renode_smoke.py`). Run on 2026-12-11. All 79 also passed in GitHub Actions on 2026-12-22 (`.github/workflows/ci.yml`). Tests added since then bring the suite to 102 (22 more backend, 1 more gateway), all passing in GitHub Actions on 2026-12-27. |

### About the latency tail

The p99 (24 ms) and max (985 ms) are much higher than the p95. They were not
investigated further. During the run the same Docker VM was also installing
packages and running test suites in other containers (see the note below), and the
scenario's XML-RPC commands to Renode may also pause the emulation (not
verified). Any of these could cause
stalls. The p95 is the headline number for that reason. A dedicated run on an
idle machine would show whether the tail comes from the pipeline itself.

### A correction made while processing this run

During the run, the backend integration test was run against the same stack.
It published 2 readings from a test device (`it-570cf8a8`). The first version
of `measure.py` mixed every device into one sequence count, so it reported
1,866 "lost" frames. That number was an artifact. `measure.py` was fixed to
measure one device, and the summary was recomputed from the saved raw log
(`python measure.py --from-raw ...`). The 2 test-device readings are excluded
and recorded as `other_device_rows_excluded: 2`. The latency percentiles
were unchanged by the fix. The summary is
`results/measurement-20261211T185808Z.json`. The 30,003-line raw log is
git-ignored because of its size.

## Reproduce

```powershell
docker compose --profile demo up -d --build
```

```powershell
docker compose --profile measure run --rm measure --seconds 600
```

The summary is written to `results/measurement-<UTC time>.json`.
