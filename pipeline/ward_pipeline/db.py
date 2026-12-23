import geopandas as gpd
from shapely import make_valid
from shapely.geometry import MultiPolygon
from shapely.geometry.base import BaseGeometry
from sqlalchemy import Engine, create_engine, text

from .config import DATABASE_URL


def engine() -> Engine:
    return create_engine(DATABASE_URL)


def upsert(eng: Engine, gdf: gpd.GeoDataFrame, table: str, key: str) -> int:
    """Insert rows, replacing any with the same key. Geometry column is `geom`."""
    if gdf.empty:
        return 0
    staging = f"_staging_{table}"
    gdf = valid(gdf.rename_geometry("geom"))
    cols = list(gdf.columns)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != key)
    with eng.begin() as conn:
        gdf.to_postgis(staging, conn, if_exists="replace", index=False)
        conn.execute(
            text(
                f"INSERT INTO {table} ({', '.join(cols)}) "
                f"SELECT {', '.join(_cast(c, table) for c in cols)} FROM {staging} "
                f"ON CONFLICT ({key}) DO UPDATE SET {updates}"
            )
        )
        conn.execute(text(f"DROP TABLE {staging}"))
    return len(gdf)


def replace_in_area(eng: Engine, gdf: gpd.GeoDataFrame, table: str, area_wkt: str) -> int:
    """For tables without a natural key: drop rows touching the area, then insert."""
    gdf = valid(gdf.rename_geometry("geom"))
    with eng.begin() as conn:
        conn.execute(
            text(f"DELETE FROM {table} WHERE ST_Intersects(geom, ST_GeomFromText(:a, 4326))"),
            {"a": area_wkt},
        )
        if not gdf.empty:
            gdf.to_postgis(table, conn, if_exists="append", index=False)
    return len(gdf)


def valid(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Repair self-intersecting and other invalid shapes from the sources. PostGIS
    overlay functions (ST_Intersection and the like) fail on them mid-analysis."""
    bad = gdf.geometry.notna() & ~gdf.geometry.is_valid
    if not bad.any():
        return gdf
    gdf = gdf.copy()
    gdf.loc[bad, gdf.geometry.name] = gdf.geometry[bad].apply(_repair)
    return gdf


def _repair(g: BaseGeometry) -> BaseGeometry:
    fixed = make_valid(g)
    if g.geom_type not in ("Polygon", "MultiPolygon"):
        return fixed
    # Repairing can leave stray lines or points next to the polygons; keep the area.
    parts = getattr(fixed, "geoms", [fixed])
    polygons = [
        p
        for part in parts
        for p in (part.geoms if part.geom_type == "MultiPolygon" else [part])
        if p.geom_type == "Polygon"
    ]
    if not polygons:
        return fixed
    if g.geom_type == "Polygon" and len(polygons) == 1:
        return polygons[0]
    return MultiPolygon(polygons)


# JSONB and array columns arrive from pandas as text; cast them on the way in.
_CASTS = {
    "census_areas": {
        "age_dist": "jsonb",
        "housing_dist": "jsonb",
        "occupation_dist": "jsonb",
        "language_dist": "jsonb",
        "commute_dist": "jsonb",
        "household_dist": "jsonb",
        "women_by_age": "jsonb",
    },
    "transit_stops": {"routes": "text[]"},
    "landmarks": {"wd_heritage": "text[]"},
}


def _cast(col: str, table: str) -> str:
    cast = _CASTS.get(table, {}).get(col)
    return f"{col}::{cast}" if cast else col
