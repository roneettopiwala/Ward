/**
 * The main menu's drawing: city blocks in isometric view, one proposal in the
 * accent colour and a few persona dots (support, oppose, neutral). Decorative,
 * deterministic (a fixed seed), drawn as one SVG.
 */

const S = 34; // px per unit
const COS = Math.cos(Math.PI / 6);
const SIN = Math.sin(Math.PI / 6);
const GRID = 9;
const LOT = 1.25;
const SIZE = 0.9;
const PROPOSAL = { gx: 4, gy: 4, h: 6.5 };

type Pt = [number, number];
const proj = (x: number, y: number, z: number): Pt => [(x - y) * COS * S, (x + y) * SIN * S - z * S];
const pts = (list: Pt[]) => list.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");

function blocks() {
  let seed = 11;
  const rnd = () => {
    seed = (seed * 9301 + 49297) % 233280;
    return seed / 233280;
  };
  const lots: { gx: number; gy: number; h: number; proposal: boolean }[] = [];
  for (let gx = 0; gx < GRID; gx++) {
    for (let gy = 0; gy < GRID; gy++) {
      if ((gx + gy) % 5 === 2 && rnd() > 0.5) continue; // open lots
      const tower = rnd() > 0.86;
      const proposal = gx === PROPOSAL.gx && gy === PROPOSAL.gy;
      const h = proposal ? PROPOSAL.h : tower ? 2.5 + rnd() * 3 : 0.4 + rnd() * 1.4;
      lots.push({ gx, gy, h, proposal });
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
      proposal: l.proposal,
      top: pts([proj(x0, y0, l.h), proj(x1, y0, l.h), proj(x1, y1, l.h), proj(x0, y1, l.h)]),
      left: pts([proj(x0, y1, l.h), proj(x1, y1, l.h), proj(x1, y1, 0), proj(x0, y1, 0)]),
      right: pts([proj(x1, y0, l.h), proj(x1, y1, l.h), proj(x1, y1, 0), proj(x1, y0, 0)]),
    };
  });
}

const BLOCKS = blocks();
const DOTS: { gx: number; gy: number; z: number; tone: "support" | "oppose" | "neutral" }[] = [
  { gx: 2, gy: 3, z: 1.6, tone: "support" },
  { gx: 3, gy: 6, z: 1.4, tone: "oppose" },
  { gx: 6, gy: 2, z: 2.2, tone: "support" },
  { gx: 5, gy: 7, z: 1.2, tone: "support" },
  { gx: 7, gy: 5, z: 1.8, tone: "oppose" },
  { gx: 1, gy: 5, z: 1.3, tone: "support" },
  { gx: 6, gy: 6, z: 1.5, tone: "neutral" },
  { gx: 3, gy: 1, z: 1.9, tone: "support" },
];
const DOT_COLOR = { support: "var(--color-support)", oppose: "var(--color-oppose)", neutral: "var(--color-neutral)" };

// The drawing's extent, for the viewBox.
const MIN_X = proj(0, GRID * LOT, 0)[0] - 10;
const MAX_X = proj(GRID * LOT, 0, 0)[0] + 10;
const MIN_Y = -8 * S;
const MAX_Y = proj(GRID * LOT, GRID * LOT, 0)[1] + 10;
export const TAG_AT = proj(PROPOSAL.gx * LOT + SIZE, PROPOSAL.gy * LOT, PROPOSAL.h);

export default function CityArt({ className }: { className?: string }) {
  const [tx, ty] = TAG_AT;
  return (
    <div className={className} aria-hidden="true">
      <svg viewBox={`${MIN_X} ${MIN_Y} ${MAX_X - MIN_X} ${MAX_Y - MIN_Y}`} className="h-full w-full overflow-visible">
        {BLOCKS.map((b) => (
          <g key={b.key}>
            <polygon points={b.left} fill={b.proposal ? "#a9cc2a" : "#1e1e21"} />
            <polygon points={b.right} fill={b.proposal ? "#7f9a1e" : "#161618"} />
            <polygon points={b.top} fill={b.proposal ? "var(--color-accent)" : "#2b2b2f"} stroke={b.proposal ? "#e6ff7a" : "#38383d"} strokeWidth="1" />
          </g>
        ))}
        {DOTS.map((d) => {
          const [x, y] = proj(d.gx * LOT + SIZE / 2, d.gy * LOT + SIZE / 2, d.z);
          return <circle key={`${d.gx}-${d.gy}`} cx={x} cy={y} r="6" fill={DOT_COLOR[d.tone]} stroke="var(--color-menu-bg)" strokeWidth="2" />;
        })}
        <foreignObject x={tx + 18} y={ty - 22} width="160" height="70">
          <div className="menu-card inline-flex flex-col gap-1 rounded-[12px] px-3.5 py-2.5">
            <span className="text-xs text-menu-muted">Proposed</span>
            <span className="flex items-center gap-2 text-sm font-medium">
              <span className="size-2 rounded-full bg-accent" />
              Condo tower
            </span>
          </div>
        </foreignObject>
      </svg>
    </div>
  );
}
