import Link from "next/link";

import CityArt from "@/components/menu/city-art";
import StatCards from "@/components/menu/stat-cards";
import WardMark from "@/components/menu/ward-mark";

const STEPS = [
  { title: "Pick a spot", text: "Select a building or lot anywhere in Toronto, or draw a new area, line or point." },
  { title: "Describe it", text: "Say what you want to build in plain words: a 30-storey tower, a park, a school." },
  {
    title: "See the response",
    text: "Get pros and cons computed from city data, and reactions from personas based on the people who live and work there.",
  },
];

/** The main menu. */
export default function Home() {
  return (
    <main className="menu-page min-h-dvh w-full">
      <section className="relative mx-auto flex min-h-dvh max-w-[1440px] flex-col px-6 pb-10 pt-8 lg:px-16">
        <header className="relative z-10 flex items-center justify-between">
          <WardMark />
          <nav aria-label="Main" className="flex gap-1 rounded-button border border-white/[0.06] bg-[#121214] p-1 text-sm">
            <a href="#how" className="flex h-9 items-center rounded-control px-4 text-menu-muted hover:text-menu-fg">
              How it works
            </a>
            <a href="#data" className="flex h-9 items-center rounded-control px-4 text-menu-muted hover:text-menu-fg">
              Data
            </a>
          </nav>
        </header>

        <CityArt className="pointer-events-none absolute right-0 top-16 hidden h-[640px] w-[62%] lg:block" />

        <div className="relative z-10 flex flex-1 flex-col justify-center gap-7 py-16 lg:max-w-[560px]">
          <p className="font-menu-mono text-xs tracking-[0.06em] text-menu-subtle">Toronto · city planning simulator</p>
          <h1 className="font-display text-[88px] font-semibold leading-[0.9] tracking-[-0.05em] sm:text-[136px]">Ward</h1>
          <p className="max-w-[500px] text-[21px] font-light leading-normal text-menu-muted">
            Build anything, anywhere in the city. See the data-driven pros and cons, and hear from the people who live
            there.
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <Link
              href="/sessions"
              className="menu-button-primary inline-flex h-[52px] items-center gap-3 rounded-button px-6 text-[15px] font-semibold"
            >
              Explore Ward
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <path d="M5 12h14M13 6l6 6-6 6" />
              </svg>
            </Link>
            <a href="#how" className="menu-button inline-flex h-[52px] items-center rounded-button px-[22px] text-[15px]">
              How it works
            </a>
          </div>
        </div>

        <div id="data" className="relative z-10 scroll-mt-8">
          <StatCards />
        </div>
      </section>

      <section id="how" className="mx-auto max-w-[1440px] scroll-mt-8 px-6 pb-24 pt-8 lg:px-16">
        <h2 className="text-[32px] tracking-[-0.03em]">
          How it <span className="text-menu-dim">works</span>
        </h2>
        <ol className="mt-8 grid gap-4 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <li key={s.title} className="menu-card flex flex-col gap-3 rounded-card p-6">
              <span className="font-menu-mono text-xs text-menu-lime-text">0{i + 1}</span>
              <span className="text-lg font-medium">{s.title}</span>
              <span className="text-[15px] leading-relaxed text-menu-muted">{s.text}</span>
            </li>
          ))}
        </ol>
      </section>
    </main>
  );
}
