import Link from "next/link";

/** The Ward logo in its tile, with the name; a link when `href` is given. */
export default function WardMark({ href }: { href?: string }) {
  const mark = (
    <>
      <span className="menu-button flex size-[34px] items-center justify-center rounded-[10px]">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
          <path d="M21 8 12 3 3 8v8l9 5 9-5z" />
          <path d="M3 8l9 5 9-5M12 13v8" />
        </svg>
      </span>
      <span className="font-display text-[19px] font-semibold tracking-[-0.03em]">Ward</span>
    </>
  );
  return href ? (
    <Link href={href} className="flex items-center gap-3 text-menu-fg">
      {mark}
    </Link>
  ) : (
    <span className="flex items-center gap-3">{mark}</span>
  );
}
