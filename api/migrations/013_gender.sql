-- Persona gender, for picking a matching voice. Sampled from the census's
-- gender counts by age (the 2021 Census publishes men+ and women+ at this level).

-- Share of women+ in each age group of a census area: {"15-24": 0.49, ...}
ALTER TABLE census_areas ADD COLUMN IF NOT EXISTS women_by_age JSONB;

-- 'woman' or 'man'; NULL for personas made before this column existed.
ALTER TABLE personas ADD COLUMN IF NOT EXISTS gender TEXT;
