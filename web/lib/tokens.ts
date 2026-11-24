/** Design tokens the map needs, read from the CSS variables in globals.css. */
export type MapTokens = {
  ground: string;
  road: string;
  building: string;
  buildingSelected: string;
  water: string;
  park: string;
  label: string;
  cycling: string;
  transit: string;
  removed: string;
  proposalPark: string;
  /** Retail parts, a shade darker so podiums read apart from towers. */
  proposalRetail: string;
  proposalGarden: string;
  /** Classes without a style of their own yet. */
  proposalBuilding: string;
  accent: string;
  bg: string;
  support: string;
  neutral: string;
  oppose: string;
};

const cssVars: Record<keyof MapTokens, string> = {
  ground: "--color-map-ground",
  road: "--color-map-road",
  building: "--color-map-building",
  buildingSelected: "--color-map-building-selected",
  water: "--color-map-water",
  park: "--color-map-park",
  label: "--color-map-label",
  cycling: "--color-map-cycling",
  transit: "--color-map-transit",
  removed: "--color-map-removed",
  proposalPark: "--color-map-proposal-park",
  proposalRetail: "--color-map-proposal-retail",
  proposalGarden: "--color-map-proposal-garden",
  proposalBuilding: "--color-map-proposal-building",
  accent: "--color-accent",
  bg: "--color-bg",
  support: "--color-support",
  neutral: "--color-neutral",
  oppose: "--color-oppose",
};

export function readMapTokens(): MapTokens {
  const style = getComputedStyle(document.documentElement);
  return Object.fromEntries(
    Object.entries(cssVars).map(([key, name]) => [key, style.getPropertyValue(name).trim()]),
  ) as MapTokens;
}
