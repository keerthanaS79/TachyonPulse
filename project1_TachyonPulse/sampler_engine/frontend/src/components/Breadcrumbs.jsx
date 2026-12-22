import { fmtPct, pct } from "../lib/tree.js";

const KEEP = 5; // long call chains: show the root, "...", then the last few frames
const clip = (s) => (s.length > 38 ? `${s.slice(0, 37)}\u2026` : s);

export default function Breadcrumbs({ focus, matches, root, colourMode, onZoom }) {
  const chain = [];
  for (let n = focus; n; n = n.parent) chain.unshift(n);
  const hidden = chain.length > KEEP + 2 ? chain.length - 1 - KEEP : 0;
  const shown = chain
    .map((node, i) => ({ node, i }))
    .filter(({ i }) => !hidden || i === 0 || i > hidden);

  return (
    <div className="crumbs">
      {shown.map(({ node, i }, k) => (
        <span key={i} className="crumb">
          {k > 0 && (
            <span className="sep">{hidden && i === hidden + 1 ? `\u203A \u2026${hidden} frames\u2026 \u203A` : "\u203A"}</span>
          )}
          {i < chain.length - 1 ? (
            <a onClick={() => onZoom(node)}>{clip(node.n)}</a>
          ) : (
            <span>{clip(node.n)}</span>
          )}
        </span>
      ))}
      {matches && !matches.invalid && (
        <span className="match">match: {fmtPct(pct(matches.total, root.v))} of all samples</span>
      )}
      {colourMode === "heat" && (
        <span className="legend">cool<i />hot (self time)</span>
      )}
    </div>
  );
}
