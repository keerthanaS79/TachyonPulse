import { forwardRef } from "react";

const Toolbar = forwardRef(function Toolbar(
  { source, sampleCount, generated, query, queryInvalid, onQuery, colourMode, onColour,
    hideIdle, onHideIdle, live, onLive, onFlip, onReset },
  searchRef,
) {
  return (
    <header className="toolbar">
      <h1>Tachyon<span>Pulse</span> &middot; Flamegraph</h1>
      {source && (
        <span className="src">{source} - {sampleCount.toLocaleString()} samples - {generated}</span>
      )}
      <span className="spacer" />
      <input
        ref={searchRef}
        type="search"
        className={queryInvalid ? "bad" : ""}
        value={query}
        onChange={(e) => onQuery(e.target.value)}
        placeholder="Search function or file (regex)  /"
      />
      <label className="ctl">
        Colour
        <select value={colourMode} onChange={(e) => onColour(e.target.value)}>
          <option value="heat">Self time (heat)</option>
          <option value="name">Function name</option>
        </select>
      </label>
      <label className="ctl">
        <input type="checkbox" checked={hideIdle} onChange={(e) => onHideIdle(e.target.checked)} /> Hide idle waits
      </label>
      <label className="ctl">
        <input type="checkbox" checked={live} onChange={(e) => onLive(e.target.checked)} /> Live refresh
      </label>
      <button onClick={onFlip} title="Switch between flame (root at bottom) and icicle (root at top)">Flip</button>
      <button onClick={onReset} title="Esc">Reset zoom</button>
    </header>
  );
});

export default Toolbar;
