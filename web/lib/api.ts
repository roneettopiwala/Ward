import type {
  BaseFeature,
  CatalogParam,
  Compromise,
  CatalogType,
  ContextCard,
  DrawRules,
  DrawTool,
  Fact,
  FactSheet,
  FeatureKind,
  Fid,
  Geometry,
  ParseResult,
  Part,
  PersonaCard,
  ProCon,
  Proposal,
  RoomShare,
  RoomState,
  Sentiment,
  TownHall,
  TownHallTurn,
} from "./types";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type FeatureDetailResponse = {
  fid: string;
  kind: FeatureKind;
  name: string | null;
  use: string | null;
  height_m: number | null;
  address: string | null;
  lot_area_m2: number | null;
  zoning: { code: string; zone_class: string | null; max_height_m: number | null } | null;
  nearest_stops: {
    fid: string;
    name: string | null;
    mode: string | null;
    routes: string[];
    distance_m: number;
  }[];
  mode: string | null;
  routes: string[];
  road_class: string | null;
  facility_type: string | null;
  installed: number | null;
  length_m: number | null;
  geometry: Geometry;
};

/** Any map feature with its details; null when it isn't in our data. */
export async function featureDetail(fid: Fid): Promise<BaseFeature | null> {
  const res = await fetch(`${API_URL}/features/${encodeURIComponent(fid)}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`features/${fid}: HTTP ${res.status}`);
  const d = (await res.json()) as FeatureDetailResponse;
  return {
    fid: d.fid,
    kind: d.kind,
    name: d.name,
    use: d.use,
    heightM: d.height_m,
    geometry: d.geometry,
    details: {
      address: d.address,
      lotAreaM2: d.lot_area_m2,
      zoning: d.zoning && {
        code: d.zoning.code,
        zoneClass: d.zoning.zone_class,
        maxHeightM: d.zoning.max_height_m,
      },
      nearestStops: d.nearest_stops.map((s) => ({
        fid: s.fid,
        name: s.name,
        mode: s.mode,
        routes: s.routes,
        distanceM: s.distance_m,
      })),
      mode: d.mode,
      routes: d.routes,
      roadClass: d.road_class,
      facilityType: d.facility_type,
      installed: d.installed,
      lengthM: d.length_m,
    },
  };
}

type CatalogResponse = {
  type: string;
  subtype: string | null;
  default_subtype: string;
  label: string;
  class_label: string;
  geometry: CatalogType["geometry"];
  params: Record<string, CatalogParam>;
  render: { kind: CatalogType["render"]["kind"]; color: string; height_param: string | null };
  impact_radius_m: number;
  storey_m: number | null;
  draw: {
    tools: DrawTool[];
    min_area_m2: number | null;
    max_area_m2: number | null;
    min_length_m: number | null;
    max_length_m: number | null;
    snap: DrawRules["snap"];
  };
}[];

export type ParseRequest = {
  prompt: string;
  geometryType: string;
  selection: {
    name: string | null;
    use: string | null;
    heightM: number | null;
    lotAreaM2: number | null;
    zoning: string | null;
  };
  /** The proposal being changed, for follow-up prompts. */
  current?: Part[];
};

/** Turn a typed prompt into proposal parts. Throws with the API's message on failure. */
export async function parsePrompt(req: ParseRequest): Promise<ParseResult> {
  const res = await fetch(`${API_URL}/proposals/parse`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      prompt: req.prompt,
      geometry_type: req.geometryType,
      selection: {
        name: req.selection.name,
        use: req.selection.use,
        height_m: req.selection.heightM,
        lot_area_m2: req.selection.lotAreaM2,
        zoning: req.selection.zoning,
      },
      current: req.current,
    }),
  });
  if (!res.ok) {
    const detail = ((await res.json().catch(() => ({}))) as { detail?: unknown }).detail;
    throw new Error(typeof detail === "string" ? detail : `HTTP ${res.status}`);
  }
  const r = (await res.json()) as {
    parts: Part[];
    replaces_existing: boolean;
    assumptions: string[];
    clarification: string | null;
  };
  return {
    parts: r.parts,
    replacesExisting: r.replaces_existing,
    assumptions: r.assumptions,
    clarification: r.clarification,
  };
}

export async function fetchCatalog(): Promise<CatalogType[]> {
  const res = await fetch(`${API_URL}/catalog`);
  if (!res.ok) throw new Error(`catalog: HTTP ${res.status}`);
  const types = (await res.json()) as CatalogResponse;
  return types.map((t) => ({
    type: t.type,
    subtype: t.subtype,
    defaultSubtype: t.default_subtype,
    label: t.label,
    classLabel: t.class_label,
    geometry: t.geometry,
    params: t.params,
    render: { kind: t.render.kind, color: t.render.color, heightParam: t.render.height_param },
    impactRadiusM: t.impact_radius_m,
    storeyM: t.storey_m,
    draw: {
      tools: t.draw.tools,
      minAreaM2: t.draw.min_area_m2,
      maxAreaM2: t.draw.max_area_m2,
      minLengthM: t.draw.min_length_m,
      maxLengthM: t.draw.max_length_m,
      snap: t.draw.snap,
    },
  }));
}

export type Route = {
  geometry: Geometry;
  lengthM: number;
  streets: string[];
  /** Each clicked point, moved to the intersection the route uses. */
  waypoints: [number, number][];
};

/** A line along the streets through the points, in order. Throws with the API's message. */
export async function routeLine(points: [number, number][], signal?: AbortSignal): Promise<Route> {
  const res = await fetch(`${API_URL}/draw/route`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ points }),
    signal,
  });
  if (!res.ok) throw new Error(await errorMessage(res, "Couldn't route that line."));
  const d = (await res.json()) as { geometry: Geometry; length_m: number; streets: string[]; waypoints: [number, number][] };
  return { geometry: d.geometry, lengthM: d.length_m, streets: d.streets, waypoints: d.waypoints };
}

export type ShapeCheck = {
  ok: boolean;
  errors: string[];
  warnings: string[];
  areaM2: number | null;
  lengthM: number | null;
  /** Buildings the shape covers. */
  overlaps: { fid: Fid; name: string | null }[];
  parks: string[];
};

/** Check a drawn shape: size, inside Toronto, off water and highways, what it covers. */
export async function validateShape(geometry: Geometry, type?: string): Promise<ShapeCheck> {
  const res = await fetch(`${API_URL}/draw/validate`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ geometry, type }),
  });
  if (!res.ok) throw new Error(await errorMessage(res, "Couldn't check that shape."));
  const d = (await res.json()) as {
    ok: boolean;
    errors: string[];
    warnings: string[];
    area_m2: number | null;
    length_m: number | null;
    overlaps: { fid: Fid; name: string | null }[];
    parks: string[];
  };
  return {
    ok: d.ok,
    errors: d.errors,
    warnings: d.warnings,
    areaM2: d.area_m2,
    lengthM: d.length_m,
    overlaps: d.overlaps,
    parks: d.parks,
  };
}

async function errorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    return typeof body.detail === "string" ? body.detail : fallback;
  } catch {
    return fallback;
  }
}

/** Store a proposal; returns the server's id. */
/** Store a proposal; `parentServerId` links a new version to the one it changes. */
export async function createProposal(p: Proposal, parentServerId?: string): Promise<string> {
  const res = await fetch(`${API_URL}/proposals`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      // The API picks the main part for type/params; components carry every part.
      type: p.parts[0].type,
      params: p.parts[0].params,
      components: p.parts,
      geometry: p.geometry,
      replaces: p.replaces,
      prompt: p.prompt,
      parent_id: parentServerId ?? null,
      commitments: p.commitments ?? [],
    }),
  });
  if (!res.ok) {
    const detail = ((await res.json().catch(() => ({}))) as { detail?: unknown }).detail;
    throw new Error(typeof detail === "string" ? detail : `HTTP ${res.status}`);
  }
  return ((await res.json()) as { id: string }).id;
}

type FactSheetEvent = {
  type_label: string;
  site_name: string;
  impact_radius_m: number;
  facts: Fact[];
};

type PersonaCardEvent = {
  persona: Omit<PersonaCard["persona"], "basedOn"> & { based_on: string | null };
  pin: [number, number];
  distance_m: number;
  bullets: string[];
  stance: number;
  stance_label: PersonaCard["stanceLabel"];
  reasons: string[];
  quote: string;
  themes: string[];
};

type ContextCardEvent = {
  neighbourhood_id: number;
  name: string;
  people: string[];
  developments_summary: string;
  recent_developments: ContextCard["recentDevelopments"];
  places: string[];
  anchors: string[];
  themes: string[];
  themes_comments: number;
  themes_scope: string;
};

export type AnalysisHandlers = {
  status: (status: string) => void;
  factSheet: (sheet: FactSheet) => void;
  context: (cards: ContextCard[]) => void;
  prosCons: (pros: ProCon[], cons: ProCon[]) => void;
  personas: (total: number) => void;
  persona: (card: PersonaCard) => void;
  sentiment: (sentiment: Sentiment) => void;
  done: () => void;
  error: (message: string) => void;
};

/** Follow a proposal's analysis over server-sent events. Returns a function that stops it. */
export function streamAnalysis(serverId: string, on: AnalysisHandlers): () => void {
  const source = new EventSource(`${API_URL}/proposals/${serverId}/events`);
  const data = <T>(e: Event) => JSON.parse((e as MessageEvent<string>).data) as T;
  let finished = false;

  source.addEventListener("status", (e) => on.status(data<{ status: string }>(e).status));
  source.addEventListener("fact_sheet", (e) => {
    const s = data<FactSheetEvent>(e);
    on.factSheet({
      typeLabel: s.type_label,
      siteName: s.site_name,
      impactRadiusM: s.impact_radius_m,
      facts: s.facts.map(({ id, label, display, source }) => ({ id, label, display, source })),
    });
  });
  source.addEventListener("context", (e) =>
    on.context(
      data<{ cards: ContextCardEvent[] }>(e).cards.map((c) => ({
        neighbourhoodId: c.neighbourhood_id,
        name: c.name,
        people: c.people,
        developmentsSummary: c.developments_summary,
        recentDevelopments: c.recent_developments,
        places: c.places,
        anchors: c.anchors,
        themes: c.themes,
        themesComments: c.themes_comments,
        themesScope: c.themes_scope,
      })),
    ),
  );
  source.addEventListener("pros_cons", (e) => {
    const r = data<{ pros: ProCon[]; cons: ProCon[] }>(e);
    on.prosCons(r.pros, r.cons);
  });
  source.addEventListener("personas", (e) => on.personas(data<{ total: number }>(e).total));
  source.addEventListener("persona", (e) => {
    const c = data<PersonaCardEvent>(e);
    on.persona({
      persona: {
        id: c.persona.id,
        name: c.persona.name,
        age: c.persona.age,
        role: c.persona.role,
        occupation: c.persona.occupation,
        tagline: c.persona.tagline,
        basedOn: c.persona.based_on,
      },
      pin: c.pin,
      distanceM: c.distance_m,
      bullets: c.bullets,
      stance: c.stance,
      stanceLabel: c.stance_label,
      reasons: c.reasons,
      quote: c.quote,
      themes: c.themes,
    });
  });
  source.addEventListener("sentiment", (e) => on.sentiment(data<Sentiment>(e)));
  source.addEventListener("done", () => {
    finished = true;
    source.close();
    on.done();
  });
  // Named "error" events carry a message; a bare error is the connection failing.
  source.addEventListener("error", (e) => {
    if (finished) return;
    finished = true;
    source.close();
    const message = e instanceof MessageEvent ? data<{ message: string }>(e).message : null;
    on.error(message ?? "Lost connection to the API.");
  });
  return () => {
    finished = true;
    source.close();
  };
}

export type SearchKind = "address" | "neighbourhood" | "park" | "landmark" | "place" | "street" | "transit";

export type SearchResult = {
  label: string;
  kind: SearchKind;
  /** What it is, when the kind alone doesn't say ("cafe", "subway"). */
  detail: string | null;
  /** A feature the map can select. */
  fid: Fid | null;
  center: [number, number];
  /** West, south, east, north. */
  bbox: [number, number, number, number] | null;
};

/** Addresses and named places matching what was typed, best first. */
export async function searchPlaces(q: string, signal?: AbortSignal): Promise<SearchResult[]> {
  const res = await fetch(`${API_URL}/search?q=${encodeURIComponent(q)}`, { signal });
  if (!res.ok) throw new Error(`search: HTTP ${res.status}`);
  return (await res.json()) as SearchResult[];
}

export type Stats = { neighbourhoods: number; parcels: number; comments: number; themes: number };

/** Counts of what Ward knows, for the main menu. */
export async function fetchStats(): Promise<Stats> {
  const res = await fetch(`${API_URL}/stats`);
  if (!res.ok) throw new Error(`stats: HTTP ${res.status}`);
  return (await res.json()) as Stats;
}

// ---------------------------------------------------------------- town halls

type TurnEvent = {
  round: number;
  seq: number;
  kind: "question" | "reply";
  persona_id: string | null;
  reply_to: string | null;
  text: string;
  room?: Record<string, { stance: number }> | null;
};

type RoomEvent = {
  start: RoomShare;
  now: RoomShare;
  shifts: {
    persona_id: string;
    name: string;
    start: number;
    now: number;
    change: number;
    reason: string;
    moved_by: string | null;
  }[];
};

type CompromiseEvent = {
  round: number;
  points: { text: string; from: number[]; speakers: string[] }[];
  still_split: string[];
};

const turn = (t: TurnEvent): TownHallTurn => ({
  round: t.round,
  seq: t.seq,
  kind: t.kind,
  personaId: t.persona_id,
  replyTo: t.reply_to,
  text: t.text,
  stances: t.room ? Object.fromEntries(Object.entries(t.room).map(([k, v]) => [k, v.stance])) : undefined,
});

const room = (r: RoomEvent): RoomState => ({
  start: r.start,
  now: r.now,
  shifts: r.shifts.map((s) => ({
    personaId: s.persona_id,
    name: s.name,
    start: s.start,
    now: s.now,
    change: s.change,
    reason: s.reason,
    movedBy: s.moved_by,
  })),
});

const compromise = (c: CompromiseEvent | null): Compromise | null =>
  c && { round: c.round, points: c.points, stillSplit: c.still_split };

/** Start a town hall for an analyzed proposal; the room is everyone who reacted. */
export async function createTownHall(proposalServerId: string): Promise<string> {
  const res = await fetch(`${API_URL}/proposals/${proposalServerId}/townhalls`, { method: "POST" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return ((await res.json()) as { id: string }).id;
}

/** A town hall as saved: who's in the room, what was said and where they stand. */
export async function fetchTownHall(id: string): Promise<TownHall | null> {
  const res = await fetch(`${API_URL}/townhalls/${id}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const t = (await res.json()) as {
    id: string;
    seats: {
      persona_id: string;
      name: string;
      tagline: string;
      start_stance: number;
      stance: number;
    }[];
    turns: TurnEvent[];
    rounds: number;
    max_rounds: number;
    room: RoomEvent;
    compromise: CompromiseEvent | null;
  };
  return {
    id: t.id,
    seats: t.seats.map((s) => ({
      personaId: s.persona_id,
      name: s.name,
      tagline: s.tagline,
      startStance: s.start_stance,
      stance: s.stance,
    })),
    turns: t.turns.map(turn),
    rounds: t.rounds,
    maxRounds: t.max_rounds,
    room: room(t.room),
    compromise: compromise(t.compromise),
  };
}

export type RoundHandlers = {
  question: (t: TownHallTurn) => void;
  speaking: (personaId: string) => void;
  /** A reply, with everyone's stance after hearing it. */
  turn: (t: TownHallTurn) => void;
  room: (room: RoomState, compromise: Compromise | null) => void;
  done: () => void;
  error: (message: string) => void;
};

/** Run one round of a town hall over server-sent events. Returns a function that stops following it. */
export function streamRound(id: string, question: string | null, on: RoundHandlers): () => void {
  const q = question ? `?question=${encodeURIComponent(question)}` : "";
  const source = new EventSource(`${API_URL}/townhalls/${id}/round${q}`);
  const data = <T>(e: Event) => JSON.parse((e as MessageEvent<string>).data) as T;
  let finished = false;
  source.addEventListener("question", (e) => on.question(turn(data<TurnEvent>(e))));
  source.addEventListener("speaking", (e) => on.speaking(data<{ persona_id: string }>(e).persona_id));
  source.addEventListener("turn", (e) => {
    on.turn(turn(data<TurnEvent>(e)));
  });
  source.addEventListener("room", (e) => {
    const r = data<{ room: RoomEvent; compromise: CompromiseEvent | null }>(e);
    on.room(room(r.room), compromise(r.compromise));
  });
  source.addEventListener("round_done", () => {
    finished = true;
    source.close();
    on.done();
  });
  source.addEventListener("error", (e) => {
    if (finished) return;
    finished = true;
    source.close();
    const message = e instanceof MessageEvent ? data<{ message: string }>(e).message : null;
    on.error(message ?? "Lost connection to the API.");
  });
  return () => {
    finished = true;
    source.close();
  };
}

export type Variant = {
  parts: Part[];
  commitments: string[];
  /** The building change asked for, in words; null when only commitments changed. */
  buildChange: string | null;
  assumptions: string[];
  /** Why the building change couldn't be applied, if it couldn't. */
  note: string | null;
};

/** The proposal revised by the town hall's latest compromise, to preview as a new version. */
export async function makeVariant(townhallId: string): Promise<Variant> {
  const res = await fetch(`${API_URL}/townhalls/${townhallId}/variant`, { method: "POST" });
  if (!res.ok) {
    const detail = ((await res.json().catch(() => ({}))) as { detail?: unknown }).detail;
    throw new Error(typeof detail === "string" ? detail : `HTTP ${res.status}`);
  }
  const v = (await res.json()) as {
    parts: Part[];
    commitments: string[];
    build_change: string | null;
    assumptions: string[];
    note: string | null;
  };
  return { parts: v.parts, commitments: v.commitments, buildChange: v.build_change, assumptions: v.assumptions, note: v.note };
}
