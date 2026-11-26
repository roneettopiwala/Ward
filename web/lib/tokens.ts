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
  proposalPlaza: string;
  proposalResidential: string;
  proposalOffice: string;
  proposalHotel: string;
  proposalSchool: string;
  proposalHealth: string;
  proposalCommunity: string;
  proposalRecreation: string;
  proposalIndustrial: string;
  proposalCivic: string;
  proposalParking: string;
  proposalStreet: string;
  proposalTransit: string;
  accent: string;
  bg: string;
  fg: string;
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
  proposalPlaza: "--color-map-proposal-plaza",
  proposalResidential: "--color-map-proposal-residential",
  proposalOffice: "--color-map-proposal-office",
  proposalHotel: "--color-map-proposal-hotel",
  proposalSchool: "--color-map-proposal-school",
  proposalHealth: "--color-map-proposal-health",
  proposalCommunity: "--color-map-proposal-community",
  proposalRecreation: "--color-map-proposal-recreation",
  proposalIndustrial: "--color-map-proposal-industrial",
  proposalCivic: "--color-map-proposal-civic",
  proposalParking: "--color-map-proposal-parking",
  proposalStreet: "--color-map-proposal-street",
  proposalTransit: "--color-map-proposal-transit",
  accent: "--color-accent",
  bg: "--color-bg",
  fg: "--color-fg",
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

/** A catalog render colour (a map token name) as CSS, for swatches in the UI. */
export function tokenColor(name: string): string {
  const cssVar = cssVars[name as keyof MapTokens];
  return cssVar ? `var(${cssVar})` : "var(--color-accent)";
}
