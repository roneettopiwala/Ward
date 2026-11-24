"use client";

import { Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { tokenColor } from "@/lib/tokens";
import type { CatalogType } from "@/lib/types";

export function Swatch({ color, className = "size-2.5" }: { color: string; className?: string }) {
  return <span aria-hidden className={`shrink-0 rounded-[2px] ${className}`} style={{ background: tokenColor(color) }} />;
}

/** Whether a type matches a search: its label, its class, or its id ("lib" finds Public library). */
function matches(t: CatalogType, query: string): boolean {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const text = `${t.label} ${t.classLabel} ${t.type} ${t.subtype ?? ""}`.toLowerCase().replace(/_/g, " ");
  return words.every((w) => text.includes(w));
}

/**
 * Pick a type from the catalog: a search box over the options, grouped by class
 * with each class's map colour. Shown inline (not as a popover) so the preview
 * card's scrolling never clips it. Arrows move, Enter picks, Escape closes.
 */
export default function TypePicker({
  options,
  current,
  label,
  onPick,
  onClose,
}: {
  options: CatalogType[];
  /** "class/subtype" of the current choice, marked in the list. */
  current?: string;
  /** What the picker is for, e.g. "Type of part 1" or "Add a part". */
  label: string;
  onPick: (t: CatalogType) => void;
  onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);

  useEffect(() => input.current?.focus(), []);

  const found = useMemo(() => options.filter((t) => matches(t, query)), [options, query]);
  // Groups in catalog order (classes are sorted by label), each class once.
  const groups = useMemo(() => {
    const out = new Map<string, CatalogType[]>();
    for (const t of found) out.set(t.type, [...(out.get(t.type) ?? []), t]);
    return [...out.values()];
  }, [found]);
  const flat = groups.flat();
  const index = Math.min(active, Math.max(0, flat.length - 1));

  useEffect(() => {
    list.current?.querySelector(`[data-index="${index}"]`)?.scrollIntoView({ block: "nearest" });
  }, [index]);

  const keyOf = (t: CatalogType) => `${t.type}/${t.subtype}`;
  const id = (i: number) => `type-option-${i}`;

  return (
    <div
      className="mt-2 rounded-control border border-border-strong bg-surface-raised"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onClose();
        } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          const step = e.key === "ArrowDown" ? 1 : -1;
          setActive((index + step + flat.length) % Math.max(1, flat.length));
        } else if (e.key === "Enter" && flat[index]) {
          e.preventDefault();
          onPick(flat[index]);
        }
      }}
    >
      <label className="flex items-center gap-2 border-b border-border px-3">
        <Search className="size-3.5 text-fg-subtle" aria-hidden />
        <input
          ref={input}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          role="combobox"
          aria-label={label}
          aria-expanded
          aria-controls="type-options"
          aria-activedescendant={flat[index] ? id(index) : undefined}
          placeholder="Search building types"
          className="h-9 w-full bg-transparent text-sm placeholder:text-fg-subtle focus:outline-none"
        />
      </label>
      <ul ref={list} id="type-options" role="listbox" aria-label={label} className="max-h-64 overflow-y-auto py-1">
        {flat.length === 0 && (
          <li className="px-3 py-2 text-xs text-fg-muted">
            Nothing matches. Describe it in the prompt instead and Ward will pick the closest class.
          </li>
        )}
        {groups.map((group) => (
          <li key={group[0].type} role="presentation">
            <p className="flex items-center gap-2 px-3 pb-1 pt-2 font-mono text-[10px] uppercase tracking-[0.14em] text-fg-subtle">
              <Swatch color={group[0].render.color} />
              {group[0].classLabel}
            </p>
            <ul role="presentation">
              {group.map((t) => {
                const i = flat.indexOf(t);
                const selected = keyOf(t) === current;
                return (
                  <li
                    key={keyOf(t)}
                    id={id(i)}
                    data-index={i}
                    role="option"
                    aria-selected={selected}
                    onMouseEnter={() => setActive(i)}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => onPick(t)}
                    className={`flex cursor-pointer items-center gap-2 py-1.5 pl-7 pr-3 text-sm ${
                      i === index ? "bg-surface text-fg" : "text-fg-muted"
                    }`}
                  >
                    {t.render.color !== group[0].render.color && <Swatch color={t.render.color} className="size-2" />}
                    <span className="flex-1">{t.label}</span>
                    {selected && <span className="font-mono text-[10px] text-fg-subtle">current</span>}
                  </li>
                );
              })}
            </ul>
          </li>
        ))}
      </ul>
    </div>
  );
}
