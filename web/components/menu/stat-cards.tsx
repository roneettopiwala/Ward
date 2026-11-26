"use client";

import { useEffect, useState } from "react";

import { fetchStats, type Stats } from "@/lib/api";

const LABELS: { key: keyof Stats; label: string }[] = [
  { key: "neighbourhoods", label: "Neighbourhoods" },
  { key: "parcels", label: "Addressed parcels" },
  { key: "comments", label: "Resident comments" },
  { key: "themes", label: "Themes residents raise" },
];

/** What Ward knows, counted live from the database (GET /stats). */
export default function StatCards() {
  const [stats, setStats] = useState<Stats | null>(null);
  useEffect(() => {
    fetchStats()
      .then(setStats)
      .catch(() => setStats(null));
  }, []);
  return (
    <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
      {LABELS.map(({ key, label }) => (
        <div key={key} className="menu-card flex flex-col gap-2.5 rounded-card px-5 py-5">
          <span className="text-[13px] text-menu-muted">{label}</span>
          <span className="text-[32px] tracking-[-0.02em]">{stats ? stats[key].toLocaleString("en-CA") : "—"}</span>
        </div>
      ))}
    </div>
  );
}
