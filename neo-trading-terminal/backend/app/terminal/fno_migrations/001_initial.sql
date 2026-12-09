CREATE TABLE fno.instruments (
    id text PRIMARY KEY,
    segment text NOT NULL,
    token text NOT NULL,
    underlying text NOT NULL,
    symbol text NOT NULL,
    kind text NOT NULL,
    expiry date,
    strike numeric,
    option_type text,
    lot_size integer CHECK (lot_size > 0),
    active boolean NOT NULL DEFAULT true
);
CREATE UNIQUE INDEX fno_active_token ON fno.instruments(segment, token) WHERE active;
CREATE INDEX fno_underlying ON fno.instruments(underlying, expiry) WHERE active;

CREATE TABLE fno.quotes_latest (
    instrument_id text PRIMARY KEY REFERENCES fno.instruments(id),
    source text NOT NULL,
    observed_at timestamptz,
    received_at timestamptz NOT NULL,
    order_at timestamptz NOT NULL,
    payload jsonb NOT NULL
);
CREATE TABLE fno.quotes_history (
    instrument_id text NOT NULL REFERENCES fno.instruments(id),
    sampled_at timestamptz NOT NULL,
    source text NOT NULL,
    observed_at timestamptz,
    received_at timestamptz NOT NULL,
    order_at timestamptz NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (instrument_id, sampled_at)
);
CREATE INDEX fno_history_sampled ON fno.quotes_history(sampled_at);

CREATE TABLE fno.collector_health (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    updated_at timestamptz NOT NULL DEFAULT now(),
    state text NOT NULL,
    details jsonb NOT NULL
);
