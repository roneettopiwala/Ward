"use client";

import { useEffect, useState } from "react";

import NewSessionDialog from "@/components/menu/new-session-dialog";
import SessionCard from "@/components/menu/session-card";
import WardMark from "@/components/menu/ward-mark";
import { deleteSession, listSessions, type SessionMeta } from "@/lib/sessions";

/** Saved sessions, last edited first, and a way to start a new one. */
export default function SessionsPage() {
  const [sessions, setSessions] = useState<SessionMeta[] | null>(null);
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);

  // Saved sessions live in this browser, so read them after the page loads.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSessions(listSessions());
  }, []);

  const q = query.trim().toLowerCase();
  const shown = (sessions ?? []).filter(
    (s) => !q || s.name.toLowerCase().includes(q) || s.start.label.toLowerCase().includes(q),
  );

  return (
    <main className="menu-page min-h-dvh w-full">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-8 px-6 pb-16 pt-8 lg:px-16">
        <header className="flex items-center justify-between">
          <WardMark href="/" />
          <span className="inline-flex items-center gap-2 font-menu-mono text-xs text-menu-subtle">
            <span className="size-1.5 rounded-full bg-accent" />
            Saved on this device
          </span>
        </header>

        <div className="mt-6 flex flex-wrap items-end justify-between gap-6">
          <div className="flex flex-col gap-2.5">
            <h1 className="text-[44px] tracking-[-0.03em]">
              Your <span className="text-menu-dim">sessions</span>
            </h1>
            <p className="text-base font-light text-menu-muted">Pick up where you left off, or start somewhere new.</p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <label className="menu-input flex h-11 w-[300px] max-w-full items-center gap-2.5 rounded-button px-3.5 text-sm">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-menu-subtle" aria-hidden="true">
                <circle cx="11" cy="11" r="7" />
                <path d="m20 20-3.5-3.5" />
              </svg>
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search sessions"
                aria-label="Search sessions"
                className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-menu-subtle"
              />
            </label>
            <button
              type="button"
              onClick={() => setCreating(true)}
              className="menu-button-primary inline-flex h-11 items-center gap-2.5 rounded-button px-[18px] text-sm font-semibold"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
                <path d="M12 5v14M5 12h14" />
              </svg>
              New session
            </button>
          </div>
        </div>

        <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          <button
            type="button"
            onClick={() => setCreating(true)}
            className="flex h-[300px] flex-col items-center justify-center gap-3.5 rounded-card border border-dashed border-white/[0.14] bg-[#141416]/50 hover:border-white/25"
          >
            <span className="flex size-[52px] items-center justify-center rounded-[14px] border border-accent/35 bg-accent/[0.08]">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="var(--color-accent)" strokeWidth="2" aria-hidden="true">
                <path d="M12 5v14M5 12h14" />
              </svg>
            </span>
            <span className="text-[17px] font-medium">Start a new session</span>
            <span className="text-sm text-menu-muted">Pick any spot in Toronto</span>
          </button>
          {shown.map((s) => (
            <SessionCard
              key={s.id}
              session={s}
              onDelete={() => {
                if (!window.confirm(`Delete "${s.name}"? This can't be undone.`)) return;
                deleteSession(s.id);
                setSessions(listSessions());
              }}
            />
          ))}
        </div>
        {sessions !== null && sessions.length > 0 && shown.length === 0 && (
          <p className="text-sm text-menu-muted">No sessions match &ldquo;{query}&rdquo;.</p>
        )}
      </div>
      {creating && <NewSessionDialog onClose={() => setCreating(false)} />}
    </main>
  );
}
