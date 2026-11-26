"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { type SearchResult, searchPlaces } from "@/lib/api";
import { createSession, type View } from "@/lib/sessions";

const QUICK: { label: string; view: View }[] = [
  { label: "Downtown", view: { center: [-79.3832, 43.6487], zoom: 15.4, pitch: 45, bearing: -17 } },
  { label: "Yonge-Eglinton", view: { center: [-79.3985, 43.7068], zoom: 15.4, pitch: 45, bearing: -17 } },
  { label: "Scarborough Centre", view: { center: [-79.2578, 43.7757], zoom: 15.2, pitch: 45, bearing: -17 } },
  { label: "Etobicoke Centre", view: { center: [-79.5345, 43.6441], zoom: 15.2, pitch: 45, bearing: -17 } },
];
const DEBOUNCE_MS = 150;
const POINT_ZOOM = 16.5;
const AREA_ZOOM = 15;

function viewOf(r: SearchResult): View {
  const center: [number, number] = r.bbox ? [(r.bbox[0] + r.bbox[2]) / 2, (r.bbox[1] + r.bbox[3]) / 2] : r.center;
  return { center, zoom: r.bbox ? AREA_ZOOM : POINT_ZOOM, pitch: 45, bearing: -17 };
}

/** Name a session and pick where it starts, then open the map there. */
export default function NewSessionDialog({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [picked, setPicked] = useState<{ label: string; view: View } | null>(null);
  const [active, setActive] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2 || q === picked?.label) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      searchPlaces(q, controller.signal)
        .then((r) => {
          setResults(r.slice(0, 5));
          setActive(0);
        })
        .catch(() => {});
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, picked]);

  const shown = query.trim().length >= 2 && query.trim() !== picked?.label ? results : [];

  const pick = (label: string, view: View) => {
    setPicked({ label, view });
    setQuery(label);
  };

  const start = () => {
    const where = picked ?? QUICK[0];
    const session = createSession(name, where);
    router.push(`/map?session=${session.id}`);
  };

  return (
    <dialog
      ref={dialog}
      aria-labelledby="new-session-title"
      onClose={onClose}
      onClick={(e) => e.target === dialog.current && dialog.current?.close()}
      className="menu-card m-auto mt-[110px] w-[560px] max-w-[calc(100vw-32px)] rounded-[20px] p-0 text-menu-fg shadow-[inset_0_1px_0_rgb(255_255_255/0.05),0_30px_80px_rgb(0_0_0/0.65)] backdrop:bg-[#050506]/60"
    >
      <form
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          start();
        }}
        className="flex flex-col gap-[22px] p-7 font-menu"
      >
        <div className="flex flex-col gap-2">
          <p className="font-menu-mono text-xs text-menu-subtle">New session</p>
          <h2 id="new-session-title" className="text-[28px] tracking-[-0.02em]">
            Where do you want to <span className="text-menu-dim">build?</span>
          </h2>
        </div>

        <label className="flex flex-col gap-2 text-[13px] text-menu-muted">
          <span>
            Name <span className="text-menu-subtle">(optional)</span>
          </span>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Eglinton corridor ideas"
            maxLength={80}
            className="menu-input h-[46px] rounded-button px-3.5 text-[15px] text-menu-fg outline-none placeholder:text-menu-subtle"
          />
        </label>

        <div className="flex flex-col gap-2">
          <label htmlFor="start-at" className="text-[13px] text-menu-muted">
            Start at
          </label>
          <div className="menu-input flex h-[46px] items-center gap-2.5 rounded-button px-3.5">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-menu-muted" aria-hidden="true">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <input
              id="start-at"
              type="text"
              role="combobox"
              aria-expanded={shown.length > 0}
              aria-controls="start-results"
              value={query}
              placeholder="Search an address or neighbourhood"
              onChange={(e) => {
                setQuery(e.target.value);
                setPicked(null);
              }}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown") {
                  e.preventDefault();
                  setActive((i) => Math.min(i + 1, shown.length - 1));
                } else if (e.key === "ArrowUp") {
                  e.preventDefault();
                  setActive((i) => Math.max(i - 1, 0));
                } else if (e.key === "Enter" && shown[active]) {
                  e.preventDefault();
                  pick(shown[active].label, viewOf(shown[active]));
                }
              }}
              className="min-w-0 flex-1 bg-transparent text-[15px] outline-none placeholder:text-menu-subtle"
            />
          </div>
          {shown.length > 0 && (
            <ul id="start-results" role="listbox" aria-label="Places" className="menu-input flex flex-col gap-0.5 rounded-button p-1.5">
              {shown.map((r, i) => (
                <li
                  key={`${r.kind}-${r.label}-${r.center.join(",")}`}
                  role="option"
                  aria-selected={i === active}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => pick(r.label, viewOf(r))}
                  className={`flex cursor-pointer items-center justify-between rounded-[9px] border px-3 py-2.5 text-sm ${
                    i === active ? "menu-button" : "border-transparent"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className={i === active ? "text-accent" : "text-menu-subtle"} aria-hidden="true">
                      <path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z" />
                      <circle cx="12" cy="9.5" r="2.5" />
                    </svg>
                    {r.label}
                  </span>
                  <span className="font-menu-mono text-[11px] capitalize text-menu-subtle">{r.detail ?? r.kind}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="flex flex-col gap-2.5">
          <span className="text-[13px] text-menu-muted">Or jump to</span>
          <div className="flex flex-wrap gap-2">
            {QUICK.map((q) => (
              <button
                key={q.label}
                type="button"
                aria-pressed={picked?.label === q.label}
                onClick={() => pick(q.label, q.view)}
                className={`h-[34px] rounded-[9px] border px-3.5 text-[13px] ${
                  picked?.label === q.label ? "border-accent bg-accent/10" : "border-white/[0.07] bg-menu-raised"
                }`}
              >
                {q.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center justify-end gap-2.5 border-t border-white/[0.06] pt-[18px]">
          <button type="button" onClick={() => dialog.current?.close()} className="menu-button h-11 rounded-button px-[18px] text-sm">
            Cancel
          </button>
          <button type="submit" className="menu-button-primary inline-flex h-11 items-center gap-2.5 rounded-button px-5 text-sm font-semibold">
            Start session
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path d="M5 12h14M13 6l6 6-6 6" />
            </svg>
          </button>
        </div>
        {!picked && <p className="-mt-3 text-right text-xs text-menu-subtle">No place picked: starts downtown.</p>}
      </form>
    </dialog>
  );
}
