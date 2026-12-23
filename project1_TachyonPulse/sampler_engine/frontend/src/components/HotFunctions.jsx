import { useMemo } from "react";
import { fmtPct, hottest, pct, where } from "../lib/tree.js";

export default function HotFunctions({ root, onPick }) {
  const rows = useMemo(() => hottest(root), [root]);
  const top = rows.length ? rows[0].s : 1;
  return (
    <section className="card">
      <h2>Hottest functions <small>by self time - click to find in graph</small></h2>
      {rows.length === 0 ? (
        <div className="empty">No self time recorded.</div>
      ) : (
        <table>
          <thead><tr><th>Function</th><th className="num">Self</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.n}|${r.f}`} className="row" onClick={() => onPick(r.n)}>
                <td>
                  <div className="fnname">{r.n}</div>
                  <div className="file">{where(r)}</div>
                  <div className="bar"><i style={{ width: `${pct(r.s, top)}%` }} /></div>
                </td>
                <td className="num">
                  <b>{fmtPct(pct(r.s, root.v))}</b>
                  <div className="file">{r.s.toLocaleString()}</div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
