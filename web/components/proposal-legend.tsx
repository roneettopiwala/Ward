"use client";

import { catalogMap, typeOf } from "@/lib/parts";
import { useMapStore } from "@/lib/store";

import { Swatch } from "./type-picker";

/**
 * What the colours on the map mean: one entry per kind of building shown in the
 * proposals and the draft, named by class (a subtype with its own colour, like a
 * community garden, by its own name). Hidden when nothing is proposed.
 */
export default function ProposalLegend() {
  const proposals = useMapStore((s) => s.proposals);
  const draft = useMapStore((s) => s.draft);
  const catalog = useMapStore((s) => s.catalog);
  const types = catalogMap(catalog);
  const parts = [...proposals.flatMap((p) => p.parts), ...(draft?.parts ?? [])];

  const entries = new Map<string, string>();
  for (const part of parts) {
    const t = typeOf(part, types);
    if (!t || entries.has(t.render.color)) continue;
    const classColor = types.get(t.type)?.render.color;
    entries.set(t.render.color, t.render.color === classColor ? t.classLabel : t.label);
  }
  if (entries.size === 0) return null;

  return (
    <ul
      aria-label="Map colours for proposed buildings"
      className="pointer-events-none absolute bottom-12 left-[72px] z-10 flex max-w-[min(440px,calc(100vw-96px))] flex-wrap gap-x-3 gap-y-1 rounded-panel border border-border bg-surface/90 px-3 py-2 text-xs text-fg-muted backdrop-blur"
    >
      {[...entries].map(([color, label]) => (
        <li key={color} className="flex items-center gap-1.5">
          <Swatch color={color} />
          {label}
        </li>
      ))}
    </ul>
  );
}
