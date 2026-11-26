"use client";

import { useEffect, useState } from "react";

/**
 * The main menu's drawing: city blocks in isometric view. It plays what Ward
 * does: a building is selected (outlined), turns into a proposal (the accent
 * colour, with a label of what it became), and personas around it react
 * (support, oppose, neutral dots); then the next one. Deterministic (a fixed
 * seed), one SVG; holds still on the first proposal when reduced motion is on.
 */

const S = 34; // px per unit
const COS = Math.cos(Math.PI / 6);
const SIN = Math.sin(Math.PI / 6);
const GRID = 9;
const LOT = 1.25;
const SIZE = 0.9;

const SELECT_MS = 1100;
const BUILT_MS = 2600;

/** The buildings that take turns becoming a proposal. */
const SCENES = [
  { gx: 4, gy: 4, h: 6.5, label: "Condo tower" },
  { gx: 2, gy: 6, h: 1.3, label: "Elementary school" },
  { gx: 6, gy: 2, h: 4.6, label: "Office tower" },
  { gx: 6, gy: 6, h: 1.1, label: "Community centre" },
  { gx: 1, gy: 2, h: 2.6, label: "Rental mid-rise" },
];

type Tone = "support" | "oppose" | "neutral";
/** Persona dots around a proposal, in lots from it, with how high they float. */
const REACTIONS: { dx: number; dy: number; z: number; tone: Tone }[] = [
  { dx: -2, dy: -1, z: 1.6, tone: "support" },
  { dx: -1, dy: 2, z: 1.4, tone: "oppose" },
  { dx: 2, dy: -2, z: 2.2, tone: "support" },
  { dx: 1, dy: 3, z: 1.2, tone: "support" },
  { dx: 3, dy: 1, z: 1.8, tone: "oppose" },
  { dx: -3, dy: 1, z: 1.3, tone: "support" },
  { dx: 2, dy: 2, z: 1.5, tone: "neutral" },
];
const DOT_COLOR: Record<Tone, string> = {
  support: "var(--color-support)",
  oppose: "var(--color-oppose)",
  neutral: "var(--color-neutral)",
};

// Face colours: plain, selected (lit, outlined) and proposed (the accent).
const FACES = {
  plain: { top: "#2b2b2f", left: "#1e1e21", right: "#161618", edge: "#38383d" },
  selected: { top: "#4a4e56", left: "#34373d", right: "#27292e", edge: "var(--color-accent)" },
  proposed: { top: "var(--color-accent)", left: "#a9cc2a", right: "#7f9a1e", edge: "#e6ff7a" },
};

type Pt = [number, number];
const proj = (x: number, y: number, z: number): Pt => [(x - y) * COS * S, (x + y) * SIN * S - z * S];
const pts = (list: Pt[]) => list.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
const sceneAt = (gx: number, gy: number) => SCENES.findIndex((s) => s.gx === gx && s.gy === gy);

function blocks() {
  let seed = 11;
  const rnd = () => {
    seed = (seed * 9301 + 49297) % 233280;
    return seed / 233280;
  };
  const lots: { gx: number; gy: number; h: number; scene: number }[] = [];
  for (let gx = 0; gx < GRID; gx++) {
    for (let gy = 0; gy < GRID; gy++) {
      const scene = sceneAt(gx, gy);
      const open = (gx + gy) % 5 === 2 && rnd() > 0.5;
      const tower = rnd() > 0.86;
      const h = tower ? 2.5 + rnd() * 3 : 0.4 + rnd() * 1.4;
      if (scene >= 0) lots.push({ gx, gy, h: SCENES[scene].h, scene });
      else if (!open) lots.push({ gx, gy, h, scene: -1 });
    }
  }
  // Far blocks first, so near ones paint over them.
  lots.sort((a, b) => a.gx + a.gy - (b.gx + b.gy) || a.gx - b.gx);
  return lots.map((l) => {
    const x0 = l.gx * LOT;
    const y0 = l.gy * LOT;
    const x1 = x0 + SIZE;
    const y1 = y0 + SIZE;
    return {
      key: `${l.gx}-${l.gy}`,
      scene: l.scene,
      top: pts([proj(x0, y0, l.h), proj(x1, y0, l.h), proj(x1, y1, l.h), proj(x0, y1, l.h)]),
      left: pts([proj(x0, y1, l.h), proj(x1, y1, l.h), proj(x1, y1, 0), proj(x0, y1, 0)]),
      right: pts([proj(x1, y0, l.h), proj(x1, y1, l.h), proj(x1, y1, 0), proj(x1, y0, 0)]),
    };
  });
}

const BLOCKS = blocks();

// The drawing's extent, for the viewBox.
const MIN_X = proj(0, GRID * LOT, 0)[0] - 10;
const MAX_X = proj(GRID * LOT, 0, 0)[0] + 10;
const MIN_Y = -8 * S;
const MAX_Y = proj(GRID * LOT, GRID * LOT, 0)[1] + 10;

export default function CityArt({ className }: { className?: string }) {
  const [scene, setScene] = useState(0);
  const [built, setBuilt] = useState(true);

  // Select a building, build it, move on to the next.
  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const timer = setTimeout(
      () => {
        if (built) {
          setScene((i) => (i + 1) % SCENES.length);
          setBuilt(false);
        } else {
          setBuilt(true);
        }
      },
      built ? BUILT_MS : SELECT_MS,
    );
    return () => clearTimeout(timer);
  }, [built, scene]);

  const current = SCENES[scene];
  const [tx, ty] = proj(current.gx * LOT + SIZE, current.gy * LOT, current.h);

  return (
    <div className={className} aria-hidden="true">
      <svg viewBox={`${MIN_X} ${MIN_Y} ${MAX_X - MIN_X} ${MAX_Y - MIN_Y}`} className="h-full w-full overflow-visible">
        {BLOCKS.map((b) => {
          const faces = b.scene !== scene ? FACES.plain : built ? FACES.proposed : FACES.selected;
          const fade = { transition: "fill 500ms ease, stroke 500ms ease" };
          return (
            <g key={b.key}>
              <polygon points={b.left} style={{ ...fade, fill: faces.left }} />
              <polygon points={b.right} style={{ ...fade, fill: faces.right }} />
              <polygon
                points={b.top}
                style={{ ...fade, fill: faces.top, stroke: faces.edge }}
                strokeWidth={b.scene === scene ? 1.5 : 1}
              />
            </g>
          );
        })}

        {/* Personas around the proposal react once it's built. */}
        {REACTIONS.map((r, i) => {
          const gx = Math.min(Math.max(current.gx + r.dx, 0), GRID - 1);
          const gy = Math.min(Math.max(current.gy + r.dy, 0), GRID - 1);
          const [x, y] = proj(gx * LOT + SIZE / 2, gy * LOT + SIZE / 2, r.z);
          return (
            <circle
              key={i}
              cx={x}
              cy={y}
              r="6"
              fill={DOT_COLOR[r.tone]}
              stroke="var(--color-menu-bg)"
              strokeWidth="2"
              style={{
                opacity: built ? 1 : 0,
                transition: `opacity 400ms ease ${built ? 300 + i * 120 : 0}ms`,
              }}
            />
          );
        })}

        <foreignObject x={tx + 18} y={ty - 22} width="190" height="70">
          <div
            key={`${scene}-${built}`}
            className="menu-card inline-flex animate-[menu-tag-in_400ms_ease-out] flex-col gap-1 rounded-[12px] px-3.5 py-2.5 whitespace-nowrap"
          >
            <span className="text-xs text-menu-muted">{built ? "Proposed" : "Selected"}</span>
            <span className="flex items-center gap-2 text-sm font-medium">
              <span className={`size-2 rounded-full ${built ? "bg-accent" : "bg-menu-subtle"}`} />
              {built ? current.label : "Existing building"}
            </span>
          </div>
        </foreignObject>
      </svg>
    </div>
  );
}
