import { fmtPct, fmtSamples, pct } from "../lib/tree.js";

export default function DetailBar({ node, root, focus, intervalMs }) {
  return (
    <div className="detail">
      <span className="fn">{node.n}</span>
      {node.f && <span className="dim">{node.f}:{node.l}</span>}
      <span>
        <b>{fmtPct(pct(node.v, root.v))}</b> of all
        <span className="dim"> &middot; {fmtSamples(node.v, intervalMs)} total</span>
      </span>
      <span>
        <b>{fmtPct(pct(node.s, root.v))}</b> self
        <span className="dim"> &middot; {node.s.toLocaleString()} samples</span>
      </span>
      {node !== root && focus !== root && (
        <span className="dim">{fmtPct(pct(node.v, focus.v))} of zoomed view</span>
      )}
    </div>
  );
}
