ALTER TABLE fno.instruments ADD COLUMN instrument_type text;

CREATE TABLE fno.ban_reports (
    effective_session date PRIMARY KEY,
    source_url text NOT NULL,
    retrieved_at timestamptz NOT NULL,
    content_sha256 text NOT NULL CHECK (length(content_sha256) = 64),
    banned_symbols text[] NOT NULL
);
