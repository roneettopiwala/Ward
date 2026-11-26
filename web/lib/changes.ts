import bbox from "@turf/bbox";
import pointOnFeature from "@turf/point-on-feature";
import type { FeatureCollection } from "geojson";
import type { Map as MapLibreMap } from "maplibre-gl";

import type { PersonaCard, Proposal, Sentiment, Stance } from "./types";

/** Room the map leaves for the results panel on the right when it flies to a change. */
export const PANEL_PADDING = { top: 80, bottom: 120, left: 80, right: 500 };
const MAX_ZOOM = 17;

/** Fly the map to a change's site, clear of the results panel. */
export function flyToProposal(map: MapLibreMap, proposal: Proposal): void {
  const [w, s, e, n] = bbox(proposal.geometry);
  map.fitBounds([w, s, e, n], {
    padding: PANEL_PADDING,
    maxZoom: MAX_ZOOM,
    pitch: map.getPitch(),
    bearing: map.getBearing(),
    duration: 1200,
  });
}

/** A numbered marker per change (1, 2, 3 in the order they were made). */
export function changesCollection(proposals: Proposal[], active: string | null): FeatureCollection {
  return {
    type: "FeatureCollection",
    features: proposals.map((p, i) => ({
      ...pointOnFeature(p.geometry),
      properties: { id: p.id, n: i + 1, active: p.id === active },
    })),
  };
}

// The stack of change cards, top right. The results panel collapses into its card's slot.
export const CARD_WIDTH = 340;
export const CARD_HEIGHT = 100;
export const CARD_GAP = 8;
/** The stack's label row and the gap under it. */
export const STACK_HEADER = 28;

/** Where a change's card sits, from the stack's top. */
export function cardTop(index: number): number {
  return STACK_HEADER + index * (CARD_HEIGHT + CARD_GAP);
}

/** Shares by stance: the server's final numbers, or a live count while cards stream in. */
export function shares(cards: PersonaCard[], sentiment: Sentiment | undefined) {
  if (sentiment) return sentiment;
  const n = cards.length || 1;
  const count = (s: Stance) => cards.filter((c) => c.stanceLabel === s).length / n;
  return { support: count("supports"), neutral: count("neutral"), oppose: count("opposes") };
}
