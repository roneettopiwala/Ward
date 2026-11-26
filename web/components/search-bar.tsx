"use client";

import { Search, X } from "lucide-react";
import type { Map as MapLibreMap } from "maplibre-gl";
import { useEffect, useRef, useState } from "react";

import { featureDetail, type SearchResult, searchPlaces } from "@/lib/api";
import { useMapStore } from "@/lib/store";

const DEBOUNCE_MS = 150;
const POINT_ZOOM = 17.5;
const AREA_MAX_ZOOM = 16.5;

const KIND_LABEL: Record<SearchResult["kind"], string> = {
  address: "address",
  neighbourhood: "neighbourhood",
  park: "park",
  landmark: "landmark",
  place: "place",
  street: "street",
  transit: "transit",
};

/** Search addresses and places, then fly there (and select it, when it's a map feature). */
export default function SearchBar({ map }: { map: MapLibreMap }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [active, setActive] = useState(0);
  const [open, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      searchPlaces(q, controller.signal)
        .then((r) => {
          setResults(r);
          setActive(0);
        })
        .catch(() => {});
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  // "/" focuses the search, as on many map sites.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/" || e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      e.preventDefault();
      input.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Results for a query since cleared to under 2 characters aren't shown.
  const shown = query.trim().length >= 2 ? results : [];
  const showList = open && shown.length > 0;

  const go = async (r: SearchResult) => {
    setQuery(r.label);
    setOpen(false);
    input.current?.blur();
    if (r.bbox) {
      map.fitBounds(r.bbox, { padding: 80, maxZoom: AREA_MAX_ZOOM, pitch: map.getPitch(), bearing: map.getBearing() });
    } else {
      map.flyTo({ center: r.center, zoom: POINT_ZOOM });
    }
    if (!r.fid) return;
    const { setTool, select } = useMapStore.getState();
    setTool("select");
    const feature = await featureDetail(r.fid).catch(() => null);
    if (feature) select(feature);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((i) => Math.min(i + 1, shown.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (e.key === "Enter" && shown[active]) {
      e.preventDefault();
      void go(shown[active]);
    } else if (e.key === "Escape") {
      e.stopPropagation();
      setOpen(false);
      input.current?.blur();
    }
  };


  return (
    <div className="absolute left-[132px] top-4 z-20 w-[320px] max-w-[calc(100vw-148px)]">
      <div className="flex h-12 items-center gap-2 rounded-panel border border-border bg-surface px-3 focus-within:border-border-strong">
        <Search className="size-4 shrink-0 text-fg-subtle" />
        <input
          ref={input}
          type="text"
          role="combobox"
          aria-label="Search for an address or place"
          aria-expanded={showList}
          aria-controls="search-results"
          aria-activedescendant={showList ? `search-result-${active}` : undefined}
          value={query}
          placeholder="Search an address or place"
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
          className="min-w-0 flex-1 bg-transparent text-sm text-fg outline-none placeholder:text-fg-subtle"
        />
        {query && (
          <button
            type="button"
            aria-label="Clear search"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              setQuery("");
              input.current?.focus();
            }}
            className="flex size-6 items-center justify-center rounded-control text-fg-subtle hover:text-fg"
          >
            <X className="size-3.5" />
          </button>
        )}
      </div>
      {showList && (
        <ul
          id="search-results"
          role="listbox"
          className="mt-1 overflow-hidden rounded-panel border border-border bg-surface py-1 shadow-2xl shadow-black/40"
        >
          {shown.map((r, i) => (
            <li
              key={`${r.kind}-${r.label}-${r.center.join(",")}`}
              id={`search-result-${i}`}
              role="option"
              aria-selected={i === active}
              // Keep focus in the input so the click lands before blur closes the list.
              onMouseDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActive(i)}
              onClick={() => void go(r)}
              className={`flex cursor-pointer items-baseline justify-between gap-3 px-3 py-2 text-sm ${
                i === active ? "bg-surface-raised text-fg" : "text-fg-muted"
              }`}
            >
              <span className="truncate">{r.label}</span>
              <span className="shrink-0 font-mono text-[10px] uppercase tracking-[0.1em] text-fg-subtle">
                {r.detail ?? KIND_LABEL[r.kind]}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
