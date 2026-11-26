import bbox from "@turf/bbox";

import type { Analysis, BaseFeature, Fid, Geometry, Proposal } from "./types";

/**
 * Sessions are saved in this browser (localStorage): an index of sessions for
 * the sessions page, and one snapshot per session with its changes, removed
 * buildings, finished results and the map view. Storage can be missing or
 * full (private windows, cleared site data), so every read and write is
 * guarded and the app still works, just without saving.
 */

const INDEX_KEY = "ward.sessions.v1";
const SNAPSHOT_KEY = (id: string) => `ward.session.v1.${id}`;

export type View = { center: [number, number]; zoom: number; pitch?: number; bearing?: number };

export type SessionMeta = {
  id: string;
  name: string;
  /** Where it started: a searched place, a quick pick or downtown. */
  start: { label: string; view: View };
  createdAt: string;
  updatedAt: string;
  /** For the session card: one label per change, and their footprints. */
  changes: { label: string; geometry: Geometry }[];
};

export type Snapshot = {
  proposals: Proposal[];
  removed: Fid[];
  /** Base features the overlay needs to draw (outlines of removed buildings). */
  features: Record<Fid, BaseFeature>;
  analyses: Record<string, Analysis>;
  view: View;
};

function read<T>(key: string): T | null {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

function write(key: string, value: unknown): boolean {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

/** Saved sessions, last edited first. */
export function listSessions(): SessionMeta[] {
  const all = read<SessionMeta[]>(INDEX_KEY) ?? [];
  return [...all].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
}

export function getSession(id: string): SessionMeta | null {
  return listSessions().find((s) => s.id === id) ?? null;
}

function saveIndex(sessions: SessionMeta[]): void {
  write(INDEX_KEY, sessions);
}

export function createSession(name: string, start: SessionMeta["start"]): SessionMeta {
  const now = new Date().toISOString();
  const session: SessionMeta = {
    id: crypto.randomUUID(),
    name: name.trim() || `${start.label} session`,
    start,
    createdAt: now,
    updatedAt: now,
    changes: [],
  };
  saveIndex([session, ...listSessions()]);
  return session;
}

export function deleteSession(id: string): void {
  saveIndex(listSessions().filter((s) => s.id !== id));
  try {
    window.localStorage.removeItem(SNAPSHOT_KEY(id));
  } catch {
    // Nothing to remove.
  }
}

export function loadSnapshot(id: string): Snapshot | null {
  const snapshot = read<Snapshot>(SNAPSHOT_KEY(id));
  if (!snapshot) return null;
  // An analysis can't resume after the page closed; offer to run it again.
  const analyses = Object.fromEntries(
    Object.entries(snapshot.analyses).map(([pid, a]): [string, Analysis] =>
      a.status === "done" || a.status === "error"
        ? [pid, a]
        : [pid, { ...a, status: "error", error: "The analysis was interrupted when the page closed." }],
    ),
  );
  return { ...snapshot, analyses };
}

/** Save a session's state and refresh its card in the index. */
export function saveSnapshot(id: string, snapshot: Snapshot, labels: string[]): void {
  write(SNAPSHOT_KEY(id), snapshot);
  const changes = snapshot.proposals.map((p, i) => ({ label: labels[i] ?? p.parts[0]?.type ?? "Change", geometry: p.geometry }));
  saveIndex(
    listSessions().map((s) => (s.id === id ? { ...s, updatedAt: new Date().toISOString(), changes } : s)),
  );
}

/** "2 days ago", for session cards. */
export function timeAgo(iso: string, now = Date.now()): string {
  const minutes = Math.round((now - Date.parse(iso)) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 7) return days === 1 ? "yesterday" : `${days} days ago`;
  const weeks = Math.round(days / 7);
  if (weeks < 5) return weeks === 1 ? "1 week ago" : `${weeks} weeks ago`;
  return new Date(iso).toLocaleDateString();
}

/** Each change's footprint as an SVG path, fitted into a w×h box (for session cards). */
export function footprints(geometries: Geometry[], w: number, h: number, pad = 24): string[] {
  if (!geometries.length) return [];
  const [minX, minY, maxX, maxY] = bbox({
    type: "GeometryCollection",
    geometries,
  });
  // Show at least ~600 m across so a single lot doesn't fill the card.
  const minSpan = 0.008;
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  const kx = Math.cos((cy * Math.PI) / 180);
  const spanX = Math.max((maxX - minX) * kx, minSpan);
  const spanY = Math.max(maxY - minY, minSpan * 0.6);
  const scale = Math.min((w - 2 * pad) / spanX, (h - 2 * pad) / spanY);
  const px = (x: number) => w / 2 + (x - cx) * kx * scale;
  const py = (y: number) => h / 2 - (y - cy) * scale;
  const ring = (coords: number[][]) =>
    coords.map(([x, y], i) => `${i ? "L" : "M"}${px(x).toFixed(1)},${py(y).toFixed(1)}`).join("") + "Z";
  const path = (g: Geometry): string => {
    switch (g.type) {
      case "Polygon":
        return g.coordinates.map(ring).join("");
      case "MultiPolygon":
        return g.coordinates.flatMap((p) => p.map(ring)).join("");
      case "LineString":
        return g.coordinates.map(([x, y], i) => `${i ? "L" : "M"}${px(x).toFixed(1)},${py(y).toFixed(1)}`).join("");
      case "Point": {
        const [x, y] = g.coordinates;
        return `M${(px(x) - 5).toFixed(1)},${py(y).toFixed(1)}a5,5 0 1,0 10,0a5,5 0 1,0 -10,0`;
      }
      default:
        return "";
    }
  };
  return geometries.map(path);
}
