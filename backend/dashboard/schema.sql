CREATE EXTENSION IF NOT EXISTS timescaledb;

-- One row per valid frame. `time` is when the gateway received the frame;
-- board_ts_ms is the board's own uptime clock at the moment it sampled.
CREATE TABLE IF NOT EXISTS readings (
    time          TIMESTAMPTZ      NOT NULL,
    device        TEXT             NOT NULL,
    seq           BIGINT           NOT NULL,
    board_ts_ms   BIGINT           NOT NULL,
    temp_c        DOUBLE PRECISION NOT NULL,
    pressure_hpa  DOUBLE PRECISION NOT NULL,
    humidity_pct  DOUBLE PRECISION NOT NULL,
    fw_dropped    INTEGER          NOT NULL,
    gw_rx_ns      BIGINT           NOT NULL,
    ingest_ns     BIGINT           NOT NULL
);
SELECT create_hypertable('readings', 'time', if_not_exists => TRUE,
                         chunk_time_interval => INTERVAL '1 hour');
CREATE INDEX IF NOT EXISTS readings_device_time ON readings (device, time DESC);
SELECT add_retention_policy('readings', INTERVAL '7 days', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS alerts (
    time       TIMESTAMPTZ      NOT NULL DEFAULT now(),
    device     TEXT             NOT NULL,
    rule       TEXT             NOT NULL,
    severity   TEXT             NOT NULL,
    state      TEXT             NOT NULL,  -- raised | cleared
    value      DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS alerts_time ON alerts (time DESC);
