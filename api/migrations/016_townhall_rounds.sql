-- Phase 11: what the room could agree on after each town hall round.

CREATE TABLE townhall_rounds (
  townhall_id  UUID NOT NULL REFERENCES townhalls(id) ON DELETE CASCADE,
  round        INT NOT NULL,
  compromise   JSONB NOT NULL,   -- {points: [{text, from: [seq]}], still_split: [text]}
  model        TEXT,
  created_at   TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (townhall_id, round)
);
