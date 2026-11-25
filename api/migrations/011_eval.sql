-- Phase 9: evaluation. Each replay of a past application is a run; its
-- measurements are metrics, overall ('all') and by slice ('theme:density', ...).

CREATE TABLE IF NOT EXISTS eval_runs (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  application_number  TEXT REFERENCES applications(application_number),
  proposal_id         UUID REFERENCES proposals(id),   -- the replayed proposal
  config              JSONB,                            -- models, persona count, prompt version
  created_at          TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS eval_metrics (
  run_id     UUID REFERENCES eval_runs(id) ON DELETE CASCADE,
  metric     TEXT NOT NULL,                   -- coverage, crime_mention_gap, stance_variance, ...
  slice      TEXT DEFAULT 'all',              -- 'all', 'model:grok', 'neighbourhood:27', ...
  value      REAL,
  PRIMARY KEY (run_id, metric, slice)
);

CREATE INDEX IF NOT EXISTS eval_runs_application_idx ON eval_runs (application_number);
