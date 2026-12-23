"use client";

import { Captions, CaptionsOff, Mic, MicOff, PhoneOff, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { type CallStatus, VoiceCall, voiceCallSupported } from "@/lib/voice-call";

type Turn = { speaker: "you" | "persona"; text: string; cut?: boolean };

const STATUS: Record<CallStatus, { label: string; dot: string }> = {
  connecting: { label: "Connecting…", dot: "bg-fg-subtle" },
  listening: { label: "Listening", dot: "bg-accent animate-pulse" },
  thinking: { label: "Thinking…", dot: "bg-fg-muted animate-pulse" },
  speaking: { label: "Speaking", dot: "bg-support" },
  ended: { label: "Call ended", dot: "bg-fg-subtle" },
};

const ENDED: Record<string, string> = {
  "hung up": "Call ended",
  "time limit": "Call ended · 5 minute limit",
  quiet: "Call ended · no one spoke for a minute",
  refused: "Couldn't start the call",
  disconnected: "Call dropped",
};

function clock(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** A live voice call with one persona, shown inside their card. */
export default function PersonaCall({
  proposalId,
  personaId,
  name,
  onClose,
}: {
  proposalId: string;
  personaId: string;
  name: string;
  onClose: () => void;
}) {
  // Only mounted after a click, so the browser check can run in the initializer.
  const [supported] = useState(voiceCallSupported);
  const [status, setStatus] = useState<CallStatus>(supported ? "connecting" : "ended");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [partial, setPartial] = useState("");
  const [captions, setCaptions] = useState(true);
  const [muted, setMuted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ended, setEnded] = useState<string | null>(null);
  const [deadline, setDeadline] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const call = useRef<VoiceCall | null>(null);
  const log = useRef<HTMLOListElement>(null);
  const first = name.split(" ")[0];

  useEffect(() => {
    if (!supported) return;
    // React may run this twice in development; a cancelled call must not touch the view.
    let active = true;
    const only =
      <A extends unknown[]>(f: (...args: A) => void) =>
      (...args: A) => {
        if (active) f(...args);
      };
    const c = new VoiceCall(proposalId, personaId, {
      onStatus: only(setStatus),
      onPartial: only(setPartial),
      onTurn: only((t) => setTurns((all) => [...all, t])),
      onInterrupted: only(() =>
        setTurns((all) =>
          all.map((t, i) => (i === all.length - 1 && t.speaker === "persona" ? { ...t, cut: true } : t)),
        ),
      ),
      onReady: only(({ maxSeconds }) => setDeadline(Date.now() + maxSeconds * 1000)),
      onError: only(setError),
      onEnded: only((reason) => setEnded(reason)),
    });
    call.current = c;
    c.start().catch(
      only((e: unknown) => {
        const denied = e instanceof DOMException && e.name === "NotAllowedError";
        setError(
          denied
            ? "Ward needs your microphone for the call. Allow it in the address bar and try again."
            : "Couldn't start the call.",
        );
        setStatus("ended");
      }),
    );
    return () => {
      active = false;
      c.end();
    };
  }, [proposalId, personaId, supported]);

  // The countdown.
  useEffect(() => {
    if (status === "ended" || deadline === null) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [status, deadline]);

  // Keep the newest caption in view.
  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight, behavior: "smooth" });
  }, [turns, partial]);

  const live = status !== "ended";
  const label = live ? STATUS[status].label : (ENDED[ended ?? ""] ?? "Call ended");

  return (
    <section aria-label={`Voice call with ${name}`} className="mt-3 rounded-control border border-border-strong bg-bg/40 p-3">
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-2 text-xs" role="status" aria-live="polite">
          <span className={`size-2 rounded-full ${STATUS[status].dot}`} aria-hidden />
          <span className="font-medium">{label}</span>
          {live && muted && <span className="text-fg-subtle">· muted</span>}
        </p>
        {live && deadline !== null && (
          <span className="font-mono text-[11px] text-fg-subtle" title="Time left on this call">
            {clock((deadline - now) / 1000)} left
          </span>
        )}
      </div>

      {(error || !supported) && (
        <p className="mt-2 text-xs text-oppose">
          {error ?? "This browser can't make voice calls. Try a recent Chrome, Edge or Firefox."}
        </p>
      )}

      {captions && (turns.length > 0 || partial) && (
        <ol ref={log} className="mt-3 flex max-h-56 flex-col gap-2 overflow-y-auto pr-1 text-sm leading-snug" aria-label="Captions">
          {turns.map((t, i) => (
            <li key={i}>
              <span className={`mr-1.5 text-xs font-semibold ${t.speaker === "you" ? "text-fg-muted" : "text-accent"}`}>
                {t.speaker === "you" ? "You" : first}
              </span>
              {t.text}
              {t.cut && <span className="text-fg-subtle"> (cut off)</span>}
            </li>
          ))}
          {partial && (
            <li className="italic text-fg-muted">
              <span className="mr-1.5 text-xs font-semibold not-italic">You</span>
              {partial}
            </li>
          )}
        </ol>
      )}
      {live && status === "listening" && turns.length === 0 && !partial && (
        <p className="mt-2 text-xs text-fg-subtle">Say hi and ask {first} what they think. You can talk over them anytime.</p>
      )}

      <div className="mt-3 flex items-center gap-2">
        {live ? (
          <>
            <button
              type="button"
              onClick={() => {
                if (call.current) call.current.muted = !muted;
                setMuted(!muted);
              }}
              aria-pressed={muted}
              aria-label={muted ? "Unmute" : "Mute"}
              className="rounded-control border border-border p-2 text-fg-muted hover:bg-surface-raised hover:text-fg"
            >
              {muted ? <MicOff className="size-4" /> : <Mic className="size-4" />}
            </button>
            <button
              type="button"
              onClick={() => setCaptions(!captions)}
              aria-pressed={captions}
              aria-label={captions ? "Hide captions" : "Show captions"}
              className="rounded-control border border-border p-2 text-fg-muted hover:bg-surface-raised hover:text-fg"
            >
              {captions ? <Captions className="size-4" /> : <CaptionsOff className="size-4" />}
            </button>
            <button
              type="button"
              onClick={() => call.current?.end()}
              className="ml-auto flex items-center gap-1.5 rounded-control border border-oppose px-3 py-1.5 text-xs font-medium text-oppose hover:bg-oppose hover:text-bg"
            >
              <PhoneOff className="size-3.5" /> End call
            </button>
          </>
        ) : (
          <button
            type="button"
            onClick={onClose}
            className="ml-auto flex items-center gap-1.5 rounded-control border border-border px-3 py-1.5 text-xs text-fg-muted hover:bg-surface-raised hover:text-fg"
          >
            <X className="size-3.5" /> Close
          </button>
        )}
      </div>
    </section>
  );
}
