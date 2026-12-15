import { useEffect, useState } from "react";

export const VIEWS = ["overview", "topology", "lifecycle", "events", "performance", "compare", "controls", "learn"] as const;
export type ViewId = (typeof VIEWS)[number];

function parse(): ViewId {
  const h = window.location.hash.replace(/^#\/?/, "");
  return (VIEWS as readonly string[]).includes(h) ? (h as ViewId) : "overview";
}

export function useHashView() {
  const [view, setViewState] = useState<ViewId>(parse);
  useEffect(() => {
    const on = () => setViewState(parse());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const setView = (v: ViewId) => {
    window.location.hash = `/${v}`;
    setViewState(v);
  };
  return { view, setView };
}
