import { Suspense } from "react";

import SessionMap from "@/components/session-map";

/** The map, for the session in ?session=… (reading the query needs a Suspense boundary). */
export default function MapPage() {
  return (
    <Suspense fallback={<main className="h-dvh w-full bg-bg" />}>
      <SessionMap />
    </Suspense>
  );
}
