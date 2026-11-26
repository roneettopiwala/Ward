import bbox from "@turf/bbox";
import buffer from "@turf/buffer";
import type { Feature, FeatureCollection, Geometry } from "geojson";
import type { FilterSpecification, StyleSpecification } from "maplibre-gl";

import { BASEMAP_SOURCE, basemapGlyphs, basemapLayers, basemapSource, FONT, labelLayers } from "./basemap";
import { buildingsLayer, citySources, groundLayers, transitLayer } from "./city-layers";
import { catalogMap, partHeight, typeOf } from "./parts";
import type { MapTokens } from "./tokens";
import type { BaseFeature, CatalogType, PersonaCard, Proposal } from "./types";

export const SELECTION_SOURCE = "selection";
export const SELECTION_CORNERS_SOURCE = "selection-corners";
export const REMOVED_SOURCE = "removed";
export const PROPOSALS_SOURCE = "proposals";
export const IMPACT_SOURCE = "impact";
export const PERSONAS_SOURCE = "personas";
export const PERSONA_PINS_LAYER = "persona-pins";
export const CHANGES_SOURCE = "changes";
export const CHANGE_MARKERS_LAYER = "change-markers";
export const CORNER_IMAGE = "corner-handle";
/** A line or lot being drawn, and its waypoints or point. */
export const DRAW_LINE_SOURCE = "draw-line";
export const DRAW_POINTS_SOURCE = "draw-points";

/** Height for a proposal whose type has no height (or isn't in the catalog). */
export const PLACEHOLDER_HEIGHT_M = 40;
/** Flat proposals (parks) sit just above the ground so buildings still occlude them. */
const FLAT_HEIGHT_M = 0.6;

const empty: FeatureCollection = { type: "FeatureCollection", features: [] };

const isArea: FilterSpecification = [
  "in",
  ["geometry-type"],
  ["literal", ["Polygon", "MultiPolygon"]],
];

/** The map style. `origin` is where the web app serves its tiles from. */
export function buildStyle(t: MapTokens, origin: string): StyleSpecification {
  return {
    version: 8,
    glyphs: basemapGlyphs,
    light: { anchor: "viewport", color: "#ffffff", intensity: 0.4, position: [1.15, 210, 30] },
    sources: {
      [BASEMAP_SOURCE]: basemapSource,
      ...citySources(origin),
      [REMOVED_SOURCE]: { type: "geojson", data: empty },
      [SELECTION_SOURCE]: { type: "geojson", data: empty },
      [SELECTION_CORNERS_SOURCE]: { type: "geojson", data: empty },
      [PROPOSALS_SOURCE]: { type: "geojson", data: empty },
      [IMPACT_SOURCE]: { type: "geojson", data: empty },
      [PERSONAS_SOURCE]: { type: "geojson", data: empty },
      [CHANGES_SOURCE]: { type: "geojson", data: empty },
      [DRAW_LINE_SOURCE]: { type: "geojson", data: empty },
      [DRAW_POINTS_SOURCE]: { type: "geojson", data: empty },
    },
    layers: [
      ...basemapLayers(t),
      ...groundLayers(t, []),
      {
        id: "selection-fill",
        type: "fill",
        source: SELECTION_SOURCE,
        filter: isArea,
        paint: { "fill-color": t.accent, "fill-opacity": 0.08 },
      },
      {
        id: "impact-fill",
        type: "fill",
        source: IMPACT_SOURCE,
        paint: { "fill-color": t.accent, "fill-opacity": 0.04 },
      },
      {
        id: "impact-outline",
        type: "line",
        source: IMPACT_SOURCE,
        paint: { "line-color": t.accent, "line-width": 1.5, "line-dasharray": [2, 2], "line-opacity": 0.7 },
      },
      buildingsLayer(t, []),
      {
        id: "proposals-area",
        type: "fill-extrusion",
        source: PROPOSALS_SOURCE,
        filter: isArea,
        paint: {
          "fill-extrusion-color": ["get", "color"],
          "fill-extrusion-base": ["get", "base"],
          "fill-extrusion-height": ["get", "height"],
          "fill-extrusion-opacity": 0.9,
        },
      },
      {
        id: "proposals-line",
        type: "line",
        source: PROPOSALS_SOURCE,
        filter: ["==", ["geometry-type"], "LineString"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": ["get", "color"],
          "line-width": ["interpolate", ["linear"], ["zoom"], 12, 3, 16, 7],
        },
      },
      {
        id: "proposals-point",
        type: "circle",
        source: PROPOSALS_SOURCE,
        filter: ["==", ["geometry-type"], "Point"],
        paint: {
          "circle-color": ["get", "color"],
          "circle-radius": 9,
          "circle-stroke-color": t.bg,
          "circle-stroke-width": 2.5,
          "circle-pitch-alignment": "map",
        },
      },
      {
        id: "removed-outline",
        type: "line",
        source: REMOVED_SOURCE,
        paint: { "line-color": t.removed, "line-width": 1.5, "line-dasharray": [3, 2] },
      },
      {
        id: "selection-outline",
        type: "line",
        source: SELECTION_SOURCE,
        filter: isArea,
        paint: { "line-color": t.accent, "line-width": 1.5, "line-dasharray": [3, 2] },
      },
      {
        // A selected street or cycling segment.
        id: "selection-line",
        type: "line",
        source: SELECTION_SOURCE,
        filter: ["==", ["geometry-type"], "LineString"],
        layout: { "line-cap": "round" },
        paint: { "line-color": t.accent, "line-width": 4, "line-opacity": 0.9 },
      },
      transitLayer(t),
      {
        id: "draw-area",
        type: "fill",
        source: DRAW_LINE_SOURCE,
        filter: isArea,
        paint: { "fill-color": t.accent, "fill-opacity": 0.18 },
      },
      {
        id: "draw-line",
        type: "line",
        source: DRAW_LINE_SOURCE,
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": t.accent, "line-width": 4 },
      },
      {
        id: "draw-points",
        type: "circle",
        source: DRAW_POINTS_SOURCE,
        paint: {
          "circle-color": t.bg,
          "circle-radius": 6,
          "circle-stroke-color": t.accent,
          "circle-stroke-width": 2.5,
          "circle-pitch-alignment": "map",
        },
      },
      {
        id: "selection-corners",
        type: "symbol",
        source: SELECTION_CORNERS_SOURCE,
        layout: { "icon-image": CORNER_IMAGE, "icon-allow-overlap": true },
      },
      ...labelLayers(t),
      // Each change's number, matching its card in the stack.
      {
        id: CHANGE_MARKERS_LAYER,
        type: "circle",
        source: CHANGES_SOURCE,
        paint: {
          "circle-color": t.accent,
          "circle-radius": ["case", ["get", "active"], 14, 11],
          "circle-stroke-color": ["case", ["get", "active"], t.fg, t.bg],
          "circle-stroke-width": ["case", ["get", "active"], 2.5, 1.5],
          "circle-pitch-alignment": "viewport",
        },
      },
      {
        id: "change-numbers",
        type: "symbol",
        source: CHANGES_SOURCE,
        layout: {
          "text-field": ["to-string", ["get", "n"]],
          "text-font": FONT,
          "text-size": 12,
          "text-allow-overlap": true,
          "text-ignore-placement": true,
        },
        paint: { "text-color": t.bg },
      },
      {
        id: PERSONA_PINS_LAYER,
        type: "circle",
        source: PERSONAS_SOURCE,
        paint: {
          "circle-color": [
            "match",
            ["get", "stance"],
            "supports",
            t.support,
            "opposes",
            t.oppose,
            t.neutral,
          ],
          "circle-radius": ["case", ["get", "focused"], 13, 10],
          "circle-stroke-color": ["case", ["get", "focused"], t.accent, t.bg],
          "circle-stroke-width": ["case", ["get", "focused"], 2.5, 1.5],
          "circle-pitch-alignment": "viewport",
        },
      },
      {
        id: "persona-initials",
        type: "symbol",
        source: PERSONAS_SOURCE,
        layout: {
          "text-field": ["get", "initial"],
          "text-font": FONT,
          "text-size": 11,
          "text-allow-overlap": true,
          "text-ignore-placement": true,
        },
        paint: { "text-color": t.bg },
      },
    ],
  };
}

/** A pin per persona, coloured by stance. */
export function personasCollection(cards: PersonaCard[], focused: string | null): FeatureCollection {
  return {
    type: "FeatureCollection",
    features: cards.map(
      (c): Feature => ({
        type: "Feature",
        properties: {
          id: c.persona.id,
          initial: c.persona.name.charAt(0).toUpperCase(),
          stance: c.stanceLabel,
          focused: c.persona.id === focused,
        },
        geometry: { type: "Point", coordinates: c.pin },
      }),
    ),
  };
}

export function toCollection(geometries: Geometry[]): FeatureCollection {
  return {
    type: "FeatureCollection",
    features: geometries.map((geometry): Feature => ({ type: "Feature", properties: {}, geometry })),
  };
}

/**
 * Proposals styled by their catalog types: one feature per part, stacked bottom
 * to top. Buildings extrude by height; a flat part (park) is a thin slab on the
 * ground, or on the roof of a mixed-use stack.
 */
export function proposalsCollection(
  proposals: Proposal[],
  catalog: CatalogType[],
  t: MapTokens,
): FeatureCollection {
  const types = catalogMap(catalog);
  return {
    type: "FeatureCollection",
    features: proposals.flatMap((p) => {
      let base = 0;
      return p.parts.map((part, i): Feature => {
        const type = typeOf(part, types);
        const render = type?.render;
        const height =
          render?.kind === "flat" ? FLAT_HEIGHT_M : render ? partHeight(part, type) : PLACEHOLDER_HEIGHT_M;
        const color = render ? t[render.color as keyof MapTokens] : undefined;
        const feature: Feature = {
          type: "Feature",
          id: `${p.id}:${i}`,
          properties: { type: part.type, base, height: base + height, color: color ?? t.accent },
          geometry: p.geometry,
        };
        base += height;
        return feature;
      });
    }),
  };
}

/** The area a proposal's metrics cover: its footprint grown by the impact radius. */
export function impactArea(geometry: Geometry, radiusM: number): FeatureCollection {
  const area = buffer(geometry, radiusM, { units: "meters" });
  if (!area) return empty;
  return area.type === "FeatureCollection" ? area : { type: "FeatureCollection", features: [area] };
}

/**
 * Corners of the footprint's bounding box, aligned to the map's rotation so
 * the selection handles sit square on screen. Uses a local flat projection,
 * which is plenty accurate at building scale.
 */
export function cornerPoints(feature: BaseFeature, bearingDeg: number): FeatureCollection {
  if (coordsOf(feature.geometry).length === 0) return empty;
  const [w, s, e, n] = bbox(feature.geometry);
  const [cx, cy] = [(w + e) / 2, (s + n) / 2];
  const kx = Math.cos((cy * Math.PI) / 180);
  const a = (bearingDeg * Math.PI) / 180;
  const [cos, sin] = [Math.cos(a), Math.sin(a)];
  // Into screen-aligned axes (u right, v up), and back.
  const toUV = ([x, y]: number[]) => {
    const [dx, dy] = [(x - cx) * kx, y - cy];
    return [dx * cos - dy * sin, dx * sin + dy * cos];
  };
  const fromUV = ([u, v]: number[]) => [cx + (u * cos + v * sin) / kx, cy - u * sin + v * cos];

  const uv = coordsOf(feature.geometry).map(toUV);
  const us = uv.map(([u]) => u);
  const vs = uv.map(([, v]) => v);
  const [u0, u1, v0, v1] = [Math.min(...us), Math.max(...us), Math.min(...vs), Math.max(...vs)];
  return toCollection(
    [
      [u0, v0],
      [u0, v1],
      [u1, v0],
      [u1, v1],
    ].map((corner) => ({ type: "Point", coordinates: fromUV(corner) })),
  );
}

function coordsOf(geometry: Geometry): number[][] {
  if (geometry.type === "Polygon") return geometry.coordinates.flat();
  if (geometry.type === "MultiPolygon") return geometry.coordinates.flat(2);
  return [];
}

/** A small square handle, drawn once so no sprite sheet is needed. */
export function cornerImage(t: MapTokens): { width: number; height: number; data: Uint8Array } {
  const size = 10;
  const hex = (c: string) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
  const [fill, edge] = [hex(t.bg), hex(t.accent)];
  const data = new Uint8Array(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const border = x < 2 || y < 2 || x >= size - 2 || y >= size - 2;
      data.set([...(border ? edge : fill), 255], (y * size + x) * 4);
    }
  }
  return { width: size, height: size, data };
}
