-- Phase 11: town halls. A moderated discussion about one proposal among the
-- personas who reacted to it.

CREATE TABLE townhalls (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  proposal_id  UUID NOT NULL REFERENCES proposals(id) ON DELETE CASCADE,
  persona_ids  UUID[] NOT NULL,                -- the room, in seating order
  created_at   TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE townhall_turns (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  townhall_id  UUID NOT NULL REFERENCES townhalls(id) ON DELETE CASCADE,
  round        INT NOT NULL,
  seq          INT NOT NULL,                   -- order within the town hall
  kind         TEXT NOT NULL,                  -- 'question' (moderator) or 'reply'
  persona_id   UUID REFERENCES personas(id),   -- the speaker, for replies
  reply_to     UUID REFERENCES personas(id),   -- who they answered, if anyone
  text         TEXT NOT NULL,
  -- After a reply: each persona's stance, why, who moved them and whether
  -- they want to speak. {persona_id: {stance, reason, moved_by, hand, to}}
  room         JSONB,
  model        TEXT,
  created_at   TIMESTAMPTZ DEFAULT now(),
  UNIQUE (townhall_id, seq)
);

CREATE INDEX ON townhalls (proposal_id);
