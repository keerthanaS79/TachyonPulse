import { useCallback, useEffect, useRef, useState } from "react";
import { prepare } from "../lib/tree.js";

/**
 * Loads the frame tree from the Python server and optionally re-loads it when the
 * collapsed-stacks file changes on disk (the hook that live streaming will reuse).
 */
export function useFlamegraph({ hideIdle, live }) {
  const [state, setState] = useState({ status: "loading" });
  const mtime = useRef(null);

  const load = useCallback(async () => {
    try {
      const res = await fetch(`/api/flamegraph?idle=${hideIdle ? "hide" : "show"}`);
      const body = await res.json();
      if (!res.ok) throw new Error(body.error || `Server error ${res.status}`);
      mtime.current = body.meta.mtime;
      const prepared = prepare(body.tree);
      setState(
        prepared.root.v
          ? { status: "ready", meta: body.meta, ...prepared }
          : { status: "empty", meta: body.meta },
      );
    } catch (e) {
      setState({ status: "error", message: e.message || "Cannot reach the TachyonPulse server." });
    }
  }, [hideIdle]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!live) return undefined;
    const id = setInterval(async () => {
      try {
        const m = await (await fetch("/api/meta")).json();
        if (m.mtime !== mtime.current) load();
      } catch {
        /* server briefly unavailable: try again on the next tick */
      }
    }, 3000);
    return () => clearInterval(id);
  }, [live, load]);

  return state;
}

export function useBlockers() {
  const [report, setReport] = useState({ blocks: [] });
  useEffect(() => {
    fetch("/api/blockers")
      .then((r) => r.json())
      .then(setReport)
      .catch(() => setReport({ blocks: [] }));
  }, []);
  return report;
}
