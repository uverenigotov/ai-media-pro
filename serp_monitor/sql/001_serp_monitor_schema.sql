-- PROPOSAL ONLY: review before applying to Neon.
-- This migration has NOT been executed against any database.

CREATE TABLE IF NOT EXISTS serp_queries (
    id BIGSERIAL PRIMARY KEY,
    query_text TEXT NOT NULL UNIQUE,
    location TEXT NOT NULL DEFAULT 'Армавир',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS serp_observations (
    id BIGSERIAL PRIMARY KEY,
    query_id BIGINT NOT NULL REFERENCES serp_queries(id),
    observed_at TIMESTAMPTZ NOT NULL,
    provider TEXT NOT NULL,
    source_kind TEXT NOT NULL CHECK (source_kind IN ('organic', 'direct_ad', 'manual_evidence')),
    position INTEGER CHECK (position IS NULL OR position > 0),
    competitor_name TEXT,
    target_url TEXT,
    evidence_url TEXT,
    is_our_business BOOLEAN NOT NULL DEFAULT FALSE,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_serp_observations_query_time
    ON serp_observations (query_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_serp_observations_competitor_time
    ON serp_observations (competitor_name, observed_at DESC);
