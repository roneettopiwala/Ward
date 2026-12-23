-- Repair invalid (mostly self-intersecting) shapes loaded before the pipeline
-- repaired them on the way in. PostGIS overlays such as ST_Intersection fail on
-- them, which broke analyses near OCAD University. Keeps only the polygon parts.

UPDATE landmarks SET geom = ST_CollectionExtract(ST_MakeValid(geom), 3)
WHERE NOT ST_IsValid(geom) AND GeometryType(geom) IN ('POLYGON', 'MULTIPOLYGON');

UPDATE buildings SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3))
WHERE NOT ST_IsValid(geom);
UPDATE parcels SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3))
WHERE NOT ST_IsValid(geom);
UPDATE parks SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3))
WHERE NOT ST_IsValid(geom);
UPDATE zoning SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3))
WHERE NOT ST_IsValid(geom);
UPDATE neighbourhoods SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3))
WHERE NOT ST_IsValid(geom);
UPDATE census_areas SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3))
WHERE NOT ST_IsValid(geom);
