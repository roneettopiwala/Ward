"use client";

import type { Map as MapLibreMap } from "maplibre-gl";
import { useLayoutEffect, useRef } from "react";

import { CARD_GAP, CARD_HEIGHT, CARD_WIDTH, flyToProposal, shares, STACK_HEADER } from "@/lib/changes";
import { catalogMap, stackLabel } from "@/lib/parts";
import { useMapStore } from "@/lib/store";

const percent = (share: number) => `${Math.round(share * 100)}%`;

/**
 * Every change made this session as a numbered card, top right, matching the
 * numbers on the map. Shown while no results panel is open (or it's
 * collapsed); a card opens its change's panel and flies the map there.
 */
export default function ChangesStack({ map }: { map: MapLibreMap }) {
  const proposals = useMapStore((s) => s.proposals);
  const analyses = useMapStore((s) => s.analyses);
  const catalog = useMapStore((s) => s.catalog);
  const active = useMapStore((s) => s.activeProposal);
  const collapsed = useMapStore((s) => s.panelCollapsed);
  const busy = useMapStore((s) => s.draft !== null || s.tool !== "select");
  const openProposal = useMapStore((s) => s.openProposal);
  const setPanelCollapsed = useMapStore((s) => s.setPanelCollapsed);
  const list = useRef<HTMLDivElement>(null);

  const shown = proposals.length > 0 && !busy && (active === null || collapsed);

  // Fade in where the panel just folded into.
  useLayoutEffect(() => {
    if (!shown || !list.current || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    list.current.animate([{ opacity: 0.4 }, { opacity: 1 }], { duration: 160, easing: "ease-out" });
  }, [shown]);

  if (!shown) return null;
  const types = catalogMap(catalog);

  return (
    <div
      ref={list}
      className="absolute right-4 top-4 z-20 flex flex-col"
      style={{ width: CARD_WIDTH, maxWidth: "calc(100vw - 32px)", gap: CARD_GAP }}
    >
      <p
        className="flex items-end px-1 font-mono text-[10px] uppercase tracking-[0.14em] text-fg-subtle"
        style={{ height: STACK_HEADER - CARD_GAP }}
      >
        Your changes · {proposals.length}
      </p>
      {proposals.map((p, i) => {
        const analysis = analyses[p.id];
        const cards = analysis?.personas ?? [];
        const s = shares(cards, analysis?.sentiment);
        const working = analysis && analysis.status !== "done" && analysis.status !== "error";
        const isActive = p.id === active;
        return (
          <button
            key={p.id}
            type="button"
            aria-label={`Open change ${i + 1}: ${stackLabel(p.parts, types)}`}
            onClick={() => {
              if (isActive) setPanelCollapsed(false);
              else openProposal(p.id);
              flyToProposal(map, p);
            }}
            style={{ height: CARD_HEIGHT }}
            className={`flex flex-col justify-center rounded-panel border bg-surface px-3.5 text-left shadow-2xl shadow-black/40 hover:border-border-strong ${
              isActive ? "border-accent" : "border-border"
            }`}
          >
            <span className="flex w-full items-center gap-2.5">
              <span className="flex size-[22px] shrink-0 items-center justify-center rounded-full bg-accent font-mono text-[11px] font-semibold text-bg">
                {i + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold">{stackLabel(p.parts, types)}</span>
                <span className="block truncate text-xs text-fg-muted">
                  {analysis?.factSheet?.siteName ?? (working ? "Analyzing…" : "")}
                </span>
              </span>
              {p.version > 1 && (
                <span className="shrink-0 rounded border border-border-strong px-1.5 font-mono text-[10px] text-fg-muted">
                  V{p.version}
                </span>
              )}
            </span>
            {cards.length > 0 ? (
              <>
                <span className="mt-2.5 flex h-1.5 w-full gap-0.5 overflow-hidden rounded-full bg-surface-raised">
                  <span className="bg-support" style={{ width: `${s.support * 100}%` }} />
                  <span className="bg-neutral" style={{ width: `${s.neutral * 100}%` }} />
                  <span className="bg-oppose" style={{ width: `${s.oppose * 100}%` }} />
                </span>
                <span className="mt-1.5 block text-xs text-fg-muted">
                  <span className="font-semibold text-fg">{percent(s.support)}</span> support ·{" "}
                  <span className="font-semibold text-fg">{percent(s.oppose)}</span> oppose
                </span>
              </>
            ) : (
              <span className="mt-2.5 block text-xs text-fg-subtle">
                {analysis?.status === "error" ? "Analysis failed" : "Gathering reactions…"}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
