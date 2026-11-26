"use client";

import Link from "next/link";

import { footprints, type SessionMeta, timeAgo } from "@/lib/sessions";

const MAP_W = 400;
const MAP_H = 156;

// The card's backdrop: a fixed street grid, so empty sessions still read as a map.
const GRID_BLOCKS = Array.from({ length: 6 * 14 }, (_, i) => {
  const r = Math.floor(i / 14);
  const c = i % 14;
  const shade = (r * 7 + c * 3) % 5;
  return { x: 8 + c * 29, y: 8 + r * 26, fill: shade === 0 ? "#1a2a1e" : shade % 2 ? "#222226" : "#2a2a2e", skip: (r * 5 + c * 7) % 9 === 0 };
});

/** A saved session: a mini map of its changes, its area, name, kinds of change and when it was edited. */
export default function SessionCard({ session, onDelete }: { session: SessionMeta; onDelete: () => void }) {
  const kinds = [...new Set(session.changes.map((c) => c.label))];
  const paths = footprints(
    session.changes.map((c) => c.geometry),
    MAP_W,
    MAP_H,
  );
  const n = session.changes.length;
  return (
    <div className="menu-card group relative flex h-[300px] flex-col rounded-card p-2">
      <Link href={`/map?session=${session.id}`} className="flex flex-1 flex-col" aria-label={`Open ${session.name}`}>
        <span className="relative block h-[156px] shrink-0 overflow-hidden rounded-[10px] border border-white/5 bg-[#0e0e10]">
          <svg viewBox={`0 0 ${MAP_W} ${MAP_H}`} preserveAspectRatio="xMidYMid slice" className="absolute inset-0 h-full w-full" aria-hidden="true">
            {GRID_BLOCKS.filter((b) => !b.skip).map((b) => (
              <rect key={`${b.x}-${b.y}`} x={b.x} y={b.y} width="22" height="19" rx="2" fill={b.fill} />
            ))}
            {paths.map((d, i) => (
              <path key={i} d={d} fill="rgb(214 254 57 / 0.9)" stroke="rgb(214 254 57 / 0.25)" strokeWidth="8" paintOrder="stroke" />
            ))}
          </svg>
          <span className="absolute left-2.5 top-2.5 rounded-control border border-white/[0.08] bg-[#0e0e10]/90 px-2 py-1 font-menu-mono text-[11px] text-menu-muted">
            {session.start.label}
          </span>
        </span>
        <span className="flex flex-col gap-2.5 px-2.5 pb-1.5 pt-3.5">
          <span className="flex items-baseline justify-between gap-3">
            <span className="truncate text-base font-medium">{session.name}</span>
            <span className="shrink-0 font-menu-mono text-xs text-menu-subtle">{timeAgo(session.updatedAt)}</span>
          </span>
          <span className="flex flex-wrap gap-1.5">
            {kinds.length ? (
              kinds.slice(0, 3).map((k) => (
                <span key={k} className="rounded-[7px] border border-white/[0.07] bg-menu-raised px-2 py-0.5 text-xs text-[#c4c4cb]">
                  {k}
                </span>
              ))
            ) : (
              <span className="text-xs text-menu-subtle">Nothing built yet</span>
            )}
          </span>
          <span className="font-menu-mono text-xs text-menu-lime-text">
            {n} {n === 1 ? "change" : "changes"}
          </span>
        </span>
      </Link>
      <button
        type="button"
        aria-label={`Delete ${session.name}`}
        title="Delete session"
        onClick={onDelete}
        className="menu-button absolute right-4 top-4 hidden size-8 items-center justify-center rounded-control text-menu-muted group-focus-within:flex group-hover:flex"
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" />
        </svg>
      </button>
    </div>
  );
}
