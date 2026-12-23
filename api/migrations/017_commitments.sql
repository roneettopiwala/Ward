-- Phase 11: conditions a proposal commits to beyond what's built (from a town
-- hall's compromise, e.g. "a set share of units as rentals").
ALTER TABLE proposals ADD COLUMN IF NOT EXISTS commitments TEXT[] NOT NULL DEFAULT '{}';
