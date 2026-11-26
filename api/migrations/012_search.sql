-- The map's search bar: fuzzy matches on addresses and place names (pg_trgm),
-- so "royl york" still finds Royal York Rd.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS parcels_address_trgm ON parcels USING gin (lower(address) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS neighbourhoods_name_trgm ON neighbourhoods USING gin (lower(name) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS parks_name_trgm ON parks USING gin (lower(name) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS landmarks_name_trgm ON landmarks USING gin (lower(name) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS pois_name_trgm ON pois USING gin (lower(name) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS streets_name_trgm ON streets USING gin (lower(name) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS transit_stops_name_trgm ON transit_stops USING gin (lower(name) gin_trgm_ops);
