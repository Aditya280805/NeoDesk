CREATE TABLE fno.strategy_definitions (
    strategy_key text PRIMARY KEY CHECK (strategy_key ~ '^[a-z][a-z0-9_]*$'),
    display_name text NOT NULL,
    calculator_version text NOT NULL,
    enabled boolean NOT NULL DEFAULT true
);

INSERT INTO fno.strategy_definitions (strategy_key, display_name, calculator_version)
VALUES ('covered_call', 'Covered Call', 'covered_call.v1');

CREATE TABLE fno.strategy_runs (
    id uuid PRIMARY KEY,
    strategy_key text NOT NULL REFERENCES fno.strategy_definitions(strategy_key),
    calculator_version text NOT NULL,
    input_cutoff timestamptz NOT NULL,
    source text NOT NULL,
    status text NOT NULL DEFAULT 'RUNNING' CHECK (status IN ('RUNNING', 'COMPLETED', 'FAILED')),
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    coverage jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(coverage) = 'object'),
    exclusion_counts jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(exclusion_counts) = 'object'),
    CHECK ((status = 'RUNNING') = (completed_at IS NULL))
);

CREATE INDEX fno_strategy_completed_runs
    ON fno.strategy_runs(strategy_key, input_cutoff DESC, id DESC)
    WHERE status = 'COMPLETED';

CREATE TABLE fno.strategy_opportunities (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES fno.strategy_runs(id) ON DELETE CASCADE,
    underlying text NOT NULL,
    expiry date,
    metrics jsonb NOT NULL CHECK (jsonb_typeof(metrics) = 'object'),
    flags text[] NOT NULL DEFAULT '{}'
);
CREATE INDEX fno_opportunity_run ON fno.strategy_opportunities(run_id, underlying, expiry, id);

CREATE TABLE fno.strategy_opportunity_legs (
    opportunity_id uuid NOT NULL REFERENCES fno.strategy_opportunities(id) ON DELETE CASCADE,
    leg_index integer NOT NULL CHECK (leg_index >= 0),
    instrument_id text NOT NULL REFERENCES fno.instruments(id),
    side text NOT NULL CHECK (side IN ('long', 'short')),
    quantity numeric NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (opportunity_id, leg_index)
);
