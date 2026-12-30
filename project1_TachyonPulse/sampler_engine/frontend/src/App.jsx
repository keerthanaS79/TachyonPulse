import { useEffect, useMemo, useRef, useState } from "react";
import Blockers from "./components/Blockers.jsx";
import Breadcrumbs from "./components/Breadcrumbs.jsx";
import DetailBar from "./components/DetailBar.jsx";
import FlameCanvas from "./components/FlameCanvas.jsx";
import HotFunctions from "./components/HotFunctions.jsx";
import Toolbar from "./components/Toolbar.jsx";
import { useBlockers, useFlamegraph } from "./hooks/useFlamegraph.js";
import { useLiveStream } from "./hooks/useLiveStream.js";
import { escapeRegex, findMatches, pathOf, resolvePath } from "./lib/tree.js";

export default function App() {
  const [hideIdle, setHideIdle] = useState(true);
  const [live, setLive] = useState(false);
  const [colourMode, setColourMode] = useState("heat");
  const [flipped, setFlipped] = useState(false);
  const [query, setQuery] = useState("");
  const [focusPath, setFocusPath] = useState([]); // path of keys from the root: survives live reloads
  const [selectedPath, setSelectedPath] = useState(null);
  const searchRef = useRef(null);

  const data = useFlamegraph({ hideIdle, live });
  const streaming = !!data.meta?.streaming; // server started with `tachyonPulse.py live`
  useEffect(() => {
    if (streaming) setLive(true);
  }, [streaming]);
  const stream = useLiveStream({ enabled: streaming && live, hideIdle });
  const view = stream ? { ...stream, meta: { ...data.meta, generated: stream.generated } } : data;
  const blockers = useBlockers();
  const ready = data.status === "ready";
  const root = ready ? data.root : null;

  const focus = useMemo(() => (root ? resolvePath(root, focusPath) || root : null), [root, focusPath]);
  const selected = useMemo(
    () => (root && selectedPath ? resolvePath(root, selectedPath) : null),
    [root, selectedPath],
  );
  const matches = useMemo(() => (root ? findMatches(root, query) : null), [root, query]);

  const zoom = (node) => {
    setFocusPath(pathOf(node));
    setSelectedPath(pathOf(node));
  };
  const reset = () => {
    setFocusPath([]);
    setSelectedPath(null);
  };
  const findFunction = (name) => setQuery(`^${escapeRegex(name)}$`);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === "/" && document.activeElement !== searchRef.current) {
        e.preventDefault();
        searchRef.current?.focus();
      } else if (e.key === "Escape") {
        setQuery("");
        reset();
        searchRef.current?.blur();
      }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);

  const toolbar = (
    <Toolbar
      ref={searchRef}
      source={view.meta?.source}
      sampleCount={root ? root.v : 0}
      generated={view.meta?.generated}
      query={query}
      queryInvalid={!!matches?.invalid}
      onQuery={setQuery}
      colourMode={colourMode}
      onColour={setColourMode}
      hideIdle={hideIdle}
      onHideIdle={setHideIdle}
      live={live}
      onLive={setLive}
      onFlip={() => setFlipped((f) => !f)}
      onReset={reset}
    />
  );

  if (!ready) {
    const text =
      data.status === "loading" ? "Loading..."
      : data.status === "empty"
        ? `No samples in this file${hideIdle ? " (idle waits are hidden - untick 'Hide idle waits' to see them)." : "."}`
        : data.message;
    return (
      <>
        {toolbar}
        <main><div className="msg">{text}</div></main>
      </>
    );
  }

  return (
    <>
      {toolbar}
      <main>
        <section className="card">
          <Breadcrumbs focus={focus} matches={matches} root={root} colourMode={colourMode} onZoom={zoom} />
          <FlameCanvas
            root={root}
            focus={focus}
            selected={selected || focus}
            matches={matches && !matches.invalid ? matches : null}
            flipped={flipped}
            colourMode={colourMode}
            maxSelf={view.maxSelf}
            intervalMs={view.meta.interval_ms}
            onZoom={zoom}
          />
          <DetailBar node={selected || focus} root={root} focus={focus} intervalMs={data.meta.interval_ms} />
        </section>
        <div className="grid">
          <HotFunctions root={root} onPick={findFunction} />
          <Blockers report={blockers} hasReport={view.meta.has_blockers} onPick={findFunction} />
        </div>
      </main>
    </>
  );
}
