import { baseName } from "../lib/tree.js";

export default function Blockers({ report, hasReport, onPick }) {
  const blocks = report.blocks || [];
  return (
    <section className="card">
      <h2>
        Event-loop blockers
        <small>{blocks.length ? `${blocks.length} found > ${report.threshold_ms} ms` : ""}</small>
      </h2>
      {blocks.length === 0 ? (
        <div className="empty">
          {hasReport ? (
            "No blocking over the threshold was observed."
          ) : (
            <>
              No blocker report loaded. Run <span className="fnname">tachyonPulse.py blockers PID --json report.json</span>{" "}
              and start the flamegraph with <span className="fnname">--blockers report.json</span>.
            </>
          )}
        </div>
      ) : (
        <table>
          <thead><tr><th>Blocking function</th><th className="num">Duration</th></tr></thead>
          <tbody>
            {blocks.map((b) => (
              <tr key={b.id} className="row" onClick={() => onPick(b.culprit.func)}>
                <td>
                  <span className={`sev ${b.severity}`}>{b.severity}</span>{" "}
                  <span className="fnname">{b.culprit.func}</span>
                  <div className="file">
                    {baseName(b.culprit.file)}:{b.culprit.line} &middot; +{b.start_s}s
                    {b.task ? ` \u00b7 ${b.task}` : ""}
                  </div>
                  {b.culprit.code && <div className="code">{b.culprit.code}</div>}
                </td>
                <td className="num">
                  <b>{b.duration_ms.toLocaleString(undefined, { maximumFractionDigits: 1 })} ms</b>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
