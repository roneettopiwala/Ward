"use client";

import { ArrowLeft, GitBranch, Pause, Send, SkipForward, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { createTownHall, fetchTownHall, makeVariant, streamRound } from "@/lib/api";
import { useMapStore } from "@/lib/store";
import type { Compromise, RoomShare, RoomState, TownHall as Hall, TownHallTurn } from "@/lib/types";

/** Rounds a town hall runs by default; the API allows a few more. */
const ROUNDS = 3;
const SUPPORT_AT = 0.2;

type Label = "supports" | "neutral" | "opposes";
const label = (stance: number): Label =>
  stance > SUPPORT_AT ? "supports" : stance < -SUPPORT_AT ? "opposes" : "neutral";
const STANCE: Record<Label, { text: string; border: string; word: string }> = {
  supports: {
    text: "text-support",
    border: "border-support/60",
    word: "Supports",
  },
  neutral: {
    text: "text-neutral",
    border: "border-neutral/60",
    word: "Neutral",
  },
  opposes: { text: "text-oppose", border: "border-oppose/60", word: "Opposes" },
};

const percent = (x: number) => `${Math.round(x * 100)}%`;
/** Change in points: "+14", "−5", "0". */
const points = (x: number) => {
  const n = Math.round(x * 100);
  return n > 0 ? `+${n}` : n < 0 ? `−${-n}` : "0";
};

function initials(name: string) {
  return name
    .split(/\s+/)
    .map((w) => w.charAt(0))
    .slice(0, 2)
    .join("")
    .toUpperCase();
}

function Caption({ children }: { children: React.ReactNode }) {
  return <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-fg-subtle">{children}</span>;
}

type Phase =
  | { kind: "loading" }
  | { kind: "idle" }
  | { kind: "running"; speaking: string | null }
  | { kind: "error"; message: string };

/** Town halls being created, by proposal, so a remount doesn't start a second one. */
const creating = new Map<string, Promise<string>>();

function startTownHall(serverId: string): Promise<string> {
  let p = creating.get(serverId);
  if (!p) {
    p = createTownHall(serverId);
    creating.set(serverId, p);
    p.catch(() => creating.delete(serverId));
  }
  return p;
}

/** A moderated town hall about the open proposal: the thread on the left, the room on the right. */
export default function TownHall() {
  const open = useMapStore((s) => s.townhallOpen);
  const proposalId = useMapStore((s) => s.activeProposal);
  const analysis = useMapStore((s) => (s.activeProposal ? s.analyses[s.activeProposal] : undefined));
  if (!open || !proposalId || !analysis?.serverId) return null;
  return (
    <Room key={proposalId} proposalId={proposalId} serverId={analysis.serverId} townhallId={analysis.townhallId} />
  );
}

function Room({ proposalId, serverId, townhallId }: { proposalId: string; serverId: string; townhallId?: string }) {
  const close = useMapStore((s) => s.setTownhallOpen);
  const update = useMapStore((s) => s.updateAnalysis);
  const focus = useMapStore((s) => s.focusPersona);
  const [hall, setHall] = useState<Hall | null>(null);
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });
  const [question, setQuestion] = useState("");
  const stop = useRef<(() => void) | null>(null);
  const threadEnd = useRef<HTMLDivElement>(null);

  // Reopen this proposal's town hall, or start one.
  useEffect(() => {
    let active = true;
    (async () => {
      let found = townhallId ? await fetchTownHall(townhallId) : null;
      if (!found) {
        const id = await startTownHall(serverId);
        update(proposalId, { townhallId: id });
        found = await fetchTownHall(id);
      }
      if (!active) return;
      setHall(found);
      setPhase(found ? { kind: "idle" } : { kind: "error", message: "Couldn't open the town hall." });
    })().catch(
      (e: Error) =>
        active &&
        setPhase({
          kind: "error",
          message: `Couldn't open the town hall: ${e.message}`,
        }),
    );
    return () => {
      active = false;
      stop.current?.();
    };
    // townhallId is read once: creating one sets it, which must not reload.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [proposalId, serverId]);

  const turnCount = hall?.turns.length ?? 0;
  useEffect(() => {
    threadEnd.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turnCount, phase]);

  if (!hall) {
    return (
      <Shell onClose={() => close(false)}>
        <p className="p-5 text-sm text-fg-muted">{phase.kind === "error" ? phase.message : "Gathering the room…"}</p>
      </Shell>
    );
  }

  const names = new Map(hall.seats.map((s) => [s.personaId, s]));
  const running = phase.kind === "running";
  const finished = hall.rounds >= hall.maxRounds;
  const lastQuestion = [...hall.turns].reverse().find((t) => t.kind === "question" && t.round === hall.rounds);

  const run = (q: string | null) => {
    setPhase({ kind: "running", speaking: null });
    setQuestion("");
    const add = (t: TownHallTurn) =>
      setHall(
        (h) =>
          h && {
            ...h,
            rounds: Math.max(h.rounds, t.round),
            turns: [...h.turns, t],
            seats: h.seats.map((s) => ({
              ...s,
              stance: t.stances?.[s.personaId] ?? s.stance,
            })),
          },
      );
    stop.current = streamRound(hall.id, q, {
      question: (t) => add(t),
      speaking: (pid) => {
        setPhase({ kind: "running", speaking: pid });
        focus(pid);
      },
      turn: add,
      room: (room: RoomState, compromise: Compromise | null) => setHall((h) => h && { ...h, room, compromise }),
      done: () => {
        stop.current = null;
        setPhase({ kind: "idle" });
        // Rounds stopped early still count; pick up the saved state.
        void fetchTownHall(hall.id).then((h) => h && setHall(h));
      },
      error: (message) => {
        stop.current = null;
        setPhase({ kind: "error", message });
      },
    });
  };

  const pause = () => {
    stop.current?.();
    stop.current = null;
    setPhase({ kind: "idle" });
    void fetchTownHall(hall.id).then((h) => h && setHall(h));
  };

  return (
    <>
      {/* The thread */}
      <section
        aria-label="Town hall discussion"
        className="absolute bottom-4 left-[132px] top-[72px] z-20 flex w-[560px] max-w-[calc(100vw-640px)] flex-col rounded-panel border border-border bg-surface/95 shadow-2xl shadow-black/40 backdrop-blur"
      >
        <header className="flex items-start justify-between gap-4 border-b border-border p-5 pb-4">
          <div className="min-w-0">
            <Caption>
              Town hall · Round {Math.max(1, hall.rounds)} of {Math.max(ROUNDS, hall.rounds)}
            </Caption>
            <h2 className="mt-1 text-lg font-semibold leading-snug">
              {lastQuestion?.text ?? (hall.rounds ? "The room is debating" : "Ask the room a question to begin")}
            </h2>
          </div>
          <div className="flex shrink-0 gap-1.5">
            {running && (
              <button
                type="button"
                onClick={pause}
                className="flex h-8 items-center gap-1.5 rounded-control border border-border-strong px-2.5 text-xs hover:bg-surface-raised"
              >
                <Pause className="size-3" /> Pause
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                pause();
                close(false);
              }}
              className="flex h-8 items-center gap-1.5 rounded-control border border-border-strong px-2.5 text-xs hover:bg-surface-raised"
            >
              End session
            </button>
          </div>
        </header>

        <ol className="flex flex-1 flex-col gap-4 overflow-y-auto p-5" aria-live="polite">
          {hall.turns.map((t, i) =>
            t.kind === "question" ? (
              <li key={t.seq} className="self-end max-w-[85%]">
                <Caption>
                  You · moderator
                  {hall.turns[i - 1]?.round !== t.round && ` · round ${t.round}`}
                </Caption>
                <p className="mt-1 rounded-panel bg-surface-raised px-3 py-2 text-sm">{t.text}</p>
              </li>
            ) : (
              <Reply
                key={t.seq}
                turn={t}
                name={names.get(t.personaId ?? "")?.name ?? "Someone"}
                tagline={names.get(t.personaId ?? "")?.tagline ?? ""}
                replyTo={t.replyTo ? names.get(t.replyTo)?.name : undefined}
                stance={stanceAt(hall, t)}
                newRound={hall.turns[i - 1]?.round !== t.round}
                onFocus={() => t.personaId && focus(t.personaId)}
              />
            ),
          )}
          {phase.kind === "running" && (
            <li className="flex items-center gap-2 text-xs text-fg-muted">
              <span className="size-2 animate-pulse rounded-full bg-accent" />
              {phase.speaking
                ? `${names.get(phase.speaking)?.name ?? "Someone"} is speaking…`
                : "The room is listening…"}
            </li>
          )}
          {phase.kind === "error" && (
            <li className="rounded-control border border-oppose/40 p-3 text-sm">{phase.message}</li>
          )}
          <div ref={threadEnd} />
        </ol>

        <form
          className="flex gap-2 border-t border-border p-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (question.trim() && !running && !finished) run(question.trim());
          }}
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            maxLength={500}
            disabled={running || finished}
            placeholder={finished ? "This town hall has run its rounds" : "Ask the room…"}
            aria-label="Ask the room"
            className="h-9 min-w-0 flex-1 rounded-control border border-border-strong bg-bg px-3 text-sm placeholder:text-fg-subtle focus:border-accent focus:outline-none disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={running || finished || !question.trim()}
            className="flex h-9 items-center gap-1.5 rounded-control bg-accent px-3 text-sm font-medium text-accent-fg disabled:opacity-40"
          >
            <Send className="size-3.5" /> Ask
          </button>
          <button
            type="button"
            onClick={() => run(null)}
            disabled={running || finished || hall.rounds === 0}
            title={hall.rounds === 0 ? "Ask a question to start" : "Let the room keep debating, without a question"}
            className="flex h-9 items-center gap-1.5 rounded-control border border-border-strong px-3 text-sm hover:bg-surface-raised disabled:opacity-40"
          >
            <SkipForward className="size-3.5" /> Next round
          </button>
        </form>
      </section>

      {/* The room */}
      <Shell
        onClose={() => {
          pause();
          close(false);
        }}
      >
        <div className="flex-1 overflow-y-auto p-5 pt-4">
          <Overall room={live(hall)} />
          <Shifts room={live(hall)} speaking={phase.kind === "running" ? phase.speaking : null} onFocus={focus} />
          <CompromiseCard
            compromise={hall.compromise}
            names={names}
            apply={running ? null : () => applyVariant(proposalId, hall.id)}
          />
        </div>
      </Shell>
    </>
  );
}

function share(stances: number[]): RoomShare {
  const n = Math.max(1, stances.length);
  const count = (l: Label) => stances.filter((x) => label(x) === l).length / n;
  return { support: count("supports"), oppose: count("opposes"), neutral: count("neutral") };
}

/** The room from everyone's latest stance, so it moves turn by turn; reasons come from the last saved state. */
function live(hall: Hall): RoomState {
  const saved = new Map(hall.room.shifts.map((s) => [s.personaId, s]));
  return {
    start: share(hall.seats.map((s) => s.startStance)),
    now: share(hall.seats.map((s) => s.stance)),
    shifts: hall.seats
      .map((s) => ({
        personaId: s.personaId,
        name: s.name,
        start: s.startStance,
        now: s.stance,
        change: s.stance - s.startStance,
        reason: saved.get(s.personaId)?.reason ?? "",
        movedBy: saved.get(s.personaId)?.movedBy ?? null,
      }))
      .sort((a, b) => Math.abs(b.change) - Math.abs(a.change)),
  };
}

/** Where the speaker stood when they spoke. */
function stanceAt(hall: Hall, t: TownHallTurn): number {
  const own = t.personaId ? t.stances?.[t.personaId] : undefined;
  return own ?? hall.seats.find((s) => s.personaId === t.personaId)?.stance ?? 0;
}

function Reply({
  turn,
  name,
  tagline,
  replyTo,
  stance,
  newRound,
  onFocus,
}: {
  turn: TownHallTurn;
  name: string;
  tagline: string;
  replyTo?: string;
  stance: number;
  newRound: boolean;
  onFocus: () => void;
}) {
  const s = STANCE[label(stance)];
  return (
    <li className="flex gap-3">
      <button
        type="button"
        onClick={onFocus}
        title={`Show ${name} on the map`}
        className={`flex size-9 shrink-0 items-center justify-center rounded-full border text-xs font-semibold ${s.border} hover:bg-surface-raised`}
      >
        {initials(name)}
      </button>
      <div className="min-w-0 flex-1">
        {newRound && <Caption>Round {turn.round}</Caption>}
        <p className="flex flex-wrap items-baseline gap-x-2 text-sm">
          <span className="font-semibold">{name}</span>
          <span className="text-xs text-fg-muted">{replyTo ? `replying to ${replyTo.split(" ")[0]}` : tagline}</span>
          <span className={`text-xs ${s.text}`}>{s.word}</span>
        </p>
        <p className="mt-1 text-sm leading-relaxed">{turn.text}</p>
      </div>
    </li>
  );
}

function Shell({ children, onClose }: { children: React.ReactNode; onClose: () => void }) {
  return (
    <aside
      aria-label="The room"
      className="absolute bottom-4 right-4 top-4 z-20 flex w-[400px] max-w-[calc(100vw-32px)] flex-col rounded-panel border border-border bg-surface shadow-2xl shadow-black/40"
    >
      <header className="flex items-center justify-between border-b border-border p-5 pb-4">
        <button
          type="button"
          onClick={onClose}
          className="flex items-center gap-1.5 text-sm text-fg-muted hover:text-fg"
        >
          <ArrowLeft className="size-4" /> Back to results
        </button>
        <button
          type="button"
          aria-label="Close town hall"
          onClick={onClose}
          className="rounded-control p-1 text-fg-muted hover:bg-surface-raised hover:text-fg"
        >
          <X className="size-4" />
        </button>
      </header>
      {children}
    </aside>
  );
}

function Overall({ room }: { room: RoomState }) {
  const parts: { key: keyof RoomShare; bg: string; word: string }[] = [
    { key: "support", bg: "bg-support", word: "support" },
    { key: "neutral", bg: "bg-neutral", word: "neutral" },
    { key: "oppose", bg: "bg-oppose", word: "oppose" },
  ];
  return (
    <section aria-label="Room overall">
      <Caption>Room overall</Caption>
      <div className="mt-2 flex h-1.5 gap-0.5 overflow-hidden rounded-full bg-surface-raised">
        {parts.map((p) => (
          <span
            key={p.key}
            className={`${p.bg} transition-[width] duration-500`}
            style={{ width: percent(room.now[p.key]) }}
          />
        ))}
      </div>
      <p className="mt-2 flex flex-wrap gap-x-4 text-xs text-fg-muted">
        {parts.map((p) => (
          <span key={p.key}>
            <span className="font-semibold text-fg">{percent(room.now[p.key])}</span> {p.word}{" "}
            <span className="font-mono text-fg-subtle">({points(room.now[p.key] - room.start[p.key])})</span>
          </span>
        ))}
      </p>
    </section>
  );
}

function Shifts({
  room,
  speaking,
  onFocus,
}: {
  room: RoomState;
  speaking: string | null;
  onFocus: (id: string) => void;
}) {
  const names = new Map(room.shifts.map((s) => [s.personaId, s.name]));
  return (
    <section className="mt-6" aria-label="Stance shifts">
      <div className="flex items-baseline justify-between">
        <Caption>Stance shifts</Caption>
        <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-fg-subtle">Oppose ← → Support</span>
      </div>
      <ul className="mt-3 flex flex-col gap-2.5">
        {room.shifts.map((s) => {
          const at = (x: number) => `${((x + 1) / 2) * 100}%`;
          const lo = Math.min(s.start, s.now);
          const hi = Math.max(s.start, s.now);
          return (
            <li key={s.personaId}>
              <button
                type="button"
                onClick={() => onFocus(s.personaId)}
                title={s.movedBy ? `${s.reason} (moved by ${names.get(s.movedBy) ?? "someone"})` : s.reason}
                className="w-full text-left"
              >
                <div className="flex items-baseline justify-between text-xs">
                  <span className={speaking === s.personaId ? "font-semibold text-accent" : "text-fg"}>{s.name}</span>
                  <span
                    className={`font-mono ${s.change > 0.005 ? "text-support" : s.change < -0.005 ? "text-oppose" : "text-fg-subtle"}`}
                  >
                    {points(s.change)}
                  </span>
                </div>
                <div className="relative mt-1 h-1.5 rounded-full bg-surface-raised">
                  <span className="absolute inset-y-0 left-1/2 w-px bg-border-strong" />
                  <span
                    className={`absolute inset-y-0 rounded-full ${s.now >= s.start ? "bg-support/60" : "bg-oppose/60"} transition-all duration-500`}
                    style={{
                      left: at(lo),
                      width: `calc(${at(hi)} - ${at(lo)})`,
                    }}
                  />
                  <span
                    className="absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-bg bg-fg transition-all duration-500"
                    style={{ left: at(s.now) }}
                  />
                </div>
              </button>
            </li>
          );
        })}
      </ul>
      <p className="mt-2 text-[11px] text-fg-subtle">Shaded from where each person started. Hover for why.</p>
    </section>
  );
}

/** Turn the room's compromise into a new version of the proposal, open in the preview card. */
async function applyVariant(proposalId: string, townhallId: string): Promise<void> {
  const v = await makeVariant(townhallId);
  const s = useMapStore.getState();
  const proposal = s.proposals.find((p) => p.id === proposalId);
  if (!proposal) throw new Error("The proposal is no longer on the map.");
  s.setTownhallOpen(false);
  s.setDraft({
    fid: proposal.siteFid,
    parts: v.parts,
    prompt: v.buildChange,
    assumptions: [...v.assumptions, ...(v.note ? [v.note] : [])],
    replacesExisting: true,
    parentId: proposal.id,
    commitments: v.commitments,
  });
}

function CompromiseCard({
  compromise,
  names,
  apply,
}: {
  compromise: Compromise | null;
  names: Map<string, { name: string }>;
  /** Null while a round is running. */
  apply: (() => Promise<void>) | null;
}) {
  const [state, setState] = useState<{ busy: boolean; error: string | null }>({ busy: false, error: null });
  return (
    <section className="mt-6 rounded-panel border border-accent/40 p-4" aria-label="Emerging compromise">
      <Caption>Emerging compromise</Caption>
      {!compromise ? (
        <p className="mt-2 text-sm text-fg-muted">Written after each round, from what people actually said.</p>
      ) : compromise.points.length === 0 ? (
        <p className="mt-2 text-sm text-fg-muted">No common ground yet.</p>
      ) : (
        <ul className="mt-2 flex flex-col gap-2.5">
          {compromise.points.map((p) => (
            <li key={p.text} className="text-sm leading-snug">
              {p.text}
              <span className="mt-0.5 block text-xs text-fg-subtle">
                {p.speakers.map((id) => names.get(id)?.name.split(" ")[0] ?? "someone").join(", ")}
              </span>
            </li>
          ))}
        </ul>
      )}
      {compromise && compromise.stillSplit.length > 0 && (
        <div className="mt-4">
          <Caption>Still split</Caption>
          <ul className="mt-1.5 flex list-disc flex-col gap-1 pl-4 text-xs text-fg-muted">
            {compromise.stillSplit.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        </div>
      )}
      {compromise && compromise.points.length > 0 && (
        <>
          <button
            type="button"
            disabled={!apply || state.busy}
            onClick={() => {
              if (!apply) return;
              setState({ busy: true, error: null });
              apply().catch((e: Error) => setState({ busy: false, error: e.message }));
            }}
            title={
              apply
                ? "Preview a new version of the proposal with these changes, then analyze it"
                : "Wait for the round to finish"
            }
            className="mt-4 flex h-9 w-full items-center justify-center gap-2 rounded-control bg-accent text-sm font-semibold text-accent-fg hover:brightness-95 disabled:opacity-40"
          >
            <GitBranch className="size-3.5" /> {state.busy ? "Writing the new version…" : "Apply as new version"}
          </button>
          {state.error && <p className="mt-2 text-xs text-oppose">{state.error}</p>}
        </>
      )}
    </section>
  );
}
