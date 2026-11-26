"use client";

import { Box } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import MapView from "@/components/map-view";
import Toolbar from "@/components/toolbar";
import { catalogMap, stackLabel } from "@/lib/parts";
import { getSession, loadSnapshot, saveSnapshot, type SessionMeta, type View } from "@/lib/sessions";
import { useMapStore } from "@/lib/store";

const SAVE_MS = 600;

/** The map for one saved session: restores its changes, then saves them as they change. */
export default function SessionMap() {
  const router = useRouter();
  const id = useSearchParams().get("session");
  const [session, setSession] = useState<{ meta: SessionMeta; view: View } | null>(null);
  const view = useRef<View | null>(null);
  const saveRef = useRef<() => void>(() => {});

  // Load the session (it lives in this browser); without one, go pick one.
  useEffect(() => {
    const meta = id ? getSession(id) : null;
    if (!meta) {
      router.replace("/sessions");
      return;
    }
    const snapshot = loadSnapshot(meta.id);
    useMapStore.getState().loadSession(snapshot);
    view.current = snapshot?.view ?? meta.start.view;
    setSession({ meta, view: view.current });
    document.title = `${meta.name} · Ward`;
  }, [id, router]);

  // Save changes, results and the view, a moment after they stop changing.
  useEffect(() => {
    if (!session) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const save = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const s = useMapStore.getState();
        const keep = new Set([...s.removed, ...s.proposals.map((p) => p.siteFid)]);
        const types = catalogMap(s.catalog);
        saveSnapshot(
          session.meta.id,
          {
            proposals: s.proposals,
            removed: s.removed,
            features: Object.fromEntries(Object.entries(s.features).filter(([fid]) => keep.has(fid))),
            analyses: Object.fromEntries(Object.entries(s.analyses).filter(([pid]) => s.proposals.some((p) => p.id === pid))),
            view: view.current ?? session.meta.start.view,
          },
          s.proposals.map((p) => stackLabel(p.parts, types)),
        );
      }, SAVE_MS);
    };
    saveRef.current = save;
    const unsubscribe = useMapStore.subscribe((state, prev) => {
      if (state.proposals !== prev.proposals || state.removed !== prev.removed || state.analyses !== prev.analyses) save();
    });
    return () => {
      unsubscribe();
      clearTimeout(timer);
    };
  }, [session]);

  if (!session) return <main className="h-dvh w-full bg-bg" />;

  return (
    <main className="relative h-dvh w-full overflow-hidden bg-bg">
      <MapView
        initialView={session.view}
        onViewChange={(v) => {
          view.current = v;
          saveRef.current();
        }}
      />

      <Link
        href="/sessions"
        title={`${session.meta.name} · back to your sessions`}
        className="absolute left-4 top-4 z-10 flex h-12 items-center gap-3 rounded-panel border border-border bg-surface px-4 hover:border-border-strong"
      >
        <Box className="size-5" strokeWidth={1.5} />
        <span className="font-semibold">Ward</span>
      </Link>

      <Toolbar />
    </main>
  );
}
