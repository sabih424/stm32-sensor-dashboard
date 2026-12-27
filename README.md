# STM32 sensor-to-cloud dashboard

Bare-metal C firmware for an STM32F401 (NUCLEO-F401RE) reads a Bosch BME280
over interrupt-driven I2C at a fixed 50 Hz, frames each sample with a sequence
number, a board timestamp and a CRC-16, and streams it out of the UART with
DMA. A Python gateway checks every CRC and publishes to MQTT (Mosquitto). A
FastAPI service stores the readings in TimescaleDB, checks threshold alerts,
and pushes committed readings to a live browser dashboard over WebSocket.

**This build runs fully virtual.** The unmodified firmware ELF runs in the
[Renode](https://renode.io) emulator on a modeled STM32F401 with an emulated
BME280. The emulated USART2 is exposed as a TCP socket, and the gateway
connects to it exactly as it would to the Nucleo's ST-LINK COM port. Every
number in [RESULTS.md](RESULTS.md) comes from this setup and is labeled that
way. See [Emulation: what is and isn't real](#emulation-what-is-and-isnt-real).

![Dashboard showing a 30 °C alert raised and cleared on the emulated board](docs/dashboard.jpg)

## Architecture

```mermaid
flowchart LR
  subgraph board["STM32F401 (Renode)"]
    TIM2["TIM2 IRQ<br/>50 Hz"] --> I2C["I2C1 IRQ state machine<br/>burst read 0xF7..0xFE"]
    BME[("BME280<br/>I2C 0x76")] --- I2C
    I2C --> Q["sample queue"] --> MAIN["main loop<br/>compensate + frame + CRC"]
    MAIN --> RING["TX ring"] --> DMA["DMA1 stream 6"] --> UART["USART2<br/>115200 8N1"]
  end
  UART -- "socket://renode:3456<br/>(COM port on real HW)" --> GW["gateway (Python)<br/>decode, CRC, seq-gap count"]
  GW -- "MQTT sensors/DEVICE/reading" --> MQ[("Mosquitto")]
  MQ --> API["dashboard service (FastAPI)<br/>batch COPY, alert rules"]
  API --> DB[("TimescaleDB<br/>readings hypertable, alerts")]
  API -- "WebSocket (after DB commit)" --> UI["browser dashboard"]
  SC["scenario.py"] -. "Renode robot server<br/>set temperature / humidity" .-> BME
```

Every box below the board runs in Docker Compose (`docker-compose.yml`).

### Firmware data path

| Stage | Mechanism | File |
|---|---|---|
| Fixed sample clock | TIM2 update interrupt, 1 MHz tick, ARR = 19 999 (50 Hz) | `firmware/src/main.c` |
| Sensor read | Interrupt-driven I2C1 master, write register pointer then repeated-START burst read of 8 bytes | `firmware/src/i2c.c` |
| Hand-off | single-producer/single-consumer queue from IRQ to main loop | `firmware/src/main.c` |
| Conversion | Bosch fixed-point compensation (T in 0.01 °C, P in Q24.8 Pa, RH in Q22.10) | `firmware/src/bme280.c` |
| Framing | `AA 55 len type seq32 ts_ms32 payload crc16` | `firmware/src/protocol.c` |
| Transmit | 1 KiB ring buffer drained by DMA1 stream 6 / channel 4 into USART2, restarted from the transfer-complete IRQ | `firmware/src/uart_tx.c` |
| Idle | `WFI` whenever the queue is empty | `firmware/src/main.c` |

The CPU never busy-waits during normal operation. Busy-waiting only happens
during sensor setup at boot, and only for a bounded number of spins.

### Wire protocol

```
off  size  field
0    2     sync  AA 55
2    1     len   payload length (14 for a reading)
3    1     type  0x01 = reading
4    4     seq   u32, +1 per frame sent
8    4     ts_ms u32, board uptime when TIM2 fired for this sample
12   14    payload: temp i32 (0.01 C), pressure u32 (0.01 Pa),
                    humidity u32 (0.001 %RH), fw_dropped u16
26   2     crc   CRC-16/CCITT-FALSE over bytes 2..25
```

* The CRC covers the header as well as the payload, so a corrupted length or
  sequence number is caught too. The decoders (C and Python) drop one byte on
  a CRC failure and rescan, so a good frame that starts inside a bad one is
  still found.
* `seq` only advances when a frame is queued for sending. Gaps the gateway
  sees therefore mean loss on the link or on the host.
* `fw_dropped` counts samples the firmware itself skipped: the I2C bus was
  still busy, the queue was full, or the TX ring was full. Firmware loss and
  link loss are counted separately.
* The same golden frame is asserted byte for byte in both the C and Python
  test suites, so the two implementations can't drift apart.

## Why bare-metal + CMake instead of STM32 HAL

* **Size and visibility.** The firmware is about 4.6 KB of flash and about
  1.2 KB of RAM. Every register write is in this repo. When the I2C driver
  misbehaved under emulation, the cause was one of those writes and not
  inside a vendor library. That debugging mattered here (see below).
* **Toolchain-only build.** CMake plus `arm-none-eabi-gcc`, and a 100-line
  register header taken from RM0368. No CubeMX project, generated code or
  vendor pack download. CI builds it on a stock Ubuntu runner.
* **Shows the peripheral sequences.** The STM32F4 I2C v1 receive sequence
  (ACK/POS/BTF handling for 1-, 2- and N-byte reads, RM0368 §18.3.3) and the
  DMA stream setup are written out by hand.
* **Trade-off.** HAL would port to another STM32 family with less work and
  covers more error cases. For a single-board, five-peripheral design, owning
  the code was worth more.

## Wiring (real hardware)

The firmware is written for this wiring, and the Renode board file
(`renode/nucleo_f401re.repl`) models the same connections.

```
 NUCLEO-F401RE                         BME280 breakout (3.3 V)
 ───────────────                       ───────────────────────
 CN6  3V3   ───────────────────────── VIN / VCC
 CN6  GND   ───────────────────────── GND
 CN5  D15 / PB8  (I2C1_SCL, AF4) ──── SCL
 CN5  D14 / PB9  (I2C1_SDA, AF4) ──── SDA
                    GND ───────────── SDO   (address 0x76)
                    3V3 ───────────── CSB   (selects I2C mode)

 USB (CN1, ST-LINK) ── PC: USART2 PA2/PA3 at 115200 8N1 appears as a COM port
 LD2 (PA5): blinks at ~1 Hz while streaming, fast while the sensor is missing
```

PB8/PB9 are configured open-drain with internal pull-ups. Most BME280
breakouts also carry 10 kΩ pull-ups.

## Running it (virtual, nothing to buy)

Needs Docker Desktop only.

```powershell
docker compose --profile demo up -d --build
```

Then open <http://localhost:8000>. This builds the firmware and boots it in
Renode, then starts Mosquitto, TimescaleDB, the gateway and the dashboard.
The `demo` profile adds `scenario.py`, which moves the emulated temperature
past the 30 °C limit once every 2 minutes, so you can see an alert raise and
clear.

Reproduce the measurements in RESULTS.md (10 minutes; writes to `results/`):

```powershell
docker compose --profile measure run --rm measure --seconds 600
```

Tests:

```powershell
docker compose run --rm --entrypoint sh firmware -c "cmake -S test -B /tmp/t -G Ninja && cmake --build /tmp/t && /tmp/t/test_firmware"
```

```powershell
cd gateway; pip install -r requirements-dev.txt; pytest
```

```powershell
cd backend; pip install -r requirements-dev.txt; pytest
```

Nothing in this project needs hardware. The firmware and gateway are written
so the same `sensor_node.bin` and `--port COMx` would work on a physical
NUCLEO-F401RE. No measurement in this repo was taken that way.

## Tests and CI

| Suite | What it covers | Count |
|---|---|---|
| `firmware/test` (C, host gcc, ASan + UBSan) | CRC check value, golden frame, streaming decoder resync, every single-bit flip rejected, BME280 compensation against the Bosch datasheet example | 17 |
| `gateway/tests` (pytest) | Python decoder vs the same golden frame, chunking, noise, sequence-gap and reboot detection, MQTT publish behavior | 21 |
| `backend/tests` (pytest) | alert hysteresis, message validation, API, WebSocket fan-out | 58 |
| `backend/tests/test_integration.py` | publish to real Mosquitto, then check the WebSocket push, TimescaleDB row and alert | 1 |
| `renode/tests/sensor_node.robot` (Robot Framework, `renode-test`, headless) | exact frame header bytes: seq 0 at 20 ms, consecutive seq on a 20 ms grid, a negative temperature set on the sensor appears in the frame, no skipped sample over 10 s | 4 |
| `tools/renode_smoke.py` | firmware in Renode over the socket UART, decoded by the gateway's parser: CRCs, no sequence gaps, 20 ms board period, set temperature comes back out | 1 |

`.github/workflows/ci.yml` cross-compiles the firmware, runs all of the above,
and runs the Robot Framework suite with `renode-test` in the pinned Renode
image. All 102 pass there.

Run the Robot suite locally:

```powershell
docker run --rm -v "${PWD}:/work" -w /tmp antmicro/renode@sha256:a254ed0e35dda17b7d3d7082cf38bcff8aa7b6e64bf016fca7af6d239edb1880 renode-test /work/renode/tests/sensor_node.robot
```

UBSan found a real bug while the host tests were being written. Bosch's
reference compensation code left-shifts negative signed values, which is
undefined behavior in C. Those shifts are now written as multiplications in
`bme280.c`.

## Emulation: what is and isn't real

| Real | Emulated |
|---|---|
| Firmware binary: same ELF that would be flashed | STM32F401 core and peripherals (Renode models) |
| Every register access, interrupt, DMA transfer and frame the firmware produces | BME280 sensor (Renode model, placeholder calibration) |
| Gateway, MQTT, TimescaleDB, dashboard, all running on the host | UART wire: a TCP socket, so no baud-rate limit and no line noise |

Things found while getting it running, which also decide how RESULTS.md is
worded:

* **Renode 1.16.1's `STM32F4_I2C` model only returns one byte per read and
  never ends the transaction toward the sensor**, so a second register read of
  the BME280 failed. The board file uses Renode's `STM32F1_I2C` model, which
  has the same I2C v1 register interface and models STOP/ACK and per-byte
  timing. It only ships in Renode nightly, so the image is pinned by digest.
* **Renode's virtual time is not locked to wall-clock time.** The board's
  sample rate is measured on the board's own clock (`ts_ms`). The rate
  frames arrive on the host is reported separately. They differ.
* **The emulated BME280's pressure input is not in physical units**, and its
  humidity has a small offset. Pressure on the dashboard is a stand-in. The
  firmware's pressure math is checked against the Bosch datasheet example in
  the C tests instead.
* **Current draw cannot be measured in emulation**, so it is not reported.

## Layout

```
firmware/        bare-metal C: src/, include/, linker script, CMake, test/
renode/          board description (.repl) and startup script (.resc)
gateway/         serial/socket -> MQTT gateway + tests
backend/         FastAPI ingest, alerts, TimescaleDB schema, dashboard page + tests
tools/           scenario driver, measurement tool, Renode smoke test
docker/          firmware build image, Mosquitto config
results/         measurement summaries (raw per-reading logs are git-ignored)
```

## License

MIT. See [LICENSE](LICENSE). The BME280 compensation math in
`firmware/src/bme280.c` follows Bosch's datasheet code and isn't mine to
license.
