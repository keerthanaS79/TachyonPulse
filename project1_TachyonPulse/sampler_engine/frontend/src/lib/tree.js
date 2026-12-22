// Helpers for the frame tree served by /api/flamegraph.
// Every node is { n: name, f: file, l: line, v: samples incl. children, s: self samples, c: children }.

export const nodeKey = (n) => `${n.n}\u0001${n.f}\u0001${n.l}`;
export const baseName = (p) => (p ? p.split(/[\\/]/).pop() : "");
export const where = (n) => (n.f ? `${baseName(n.f)}:${n.l}` : "");
export const pct = (a, b) => (b ? (100 * a) / b : 0);
export const fmtPct = (x) => `${x >= 10 ? x.toFixed(1) : x >= 0.1 ? x.toFixed(2) : x.toFixed(3)}%`;

export function fmtSamples(v, intervalMs) {
  let s = `${v.toLocaleString()} samples`;
  if (intervalMs) s += ` (~${(v * intervalMs).toLocaleString(undefined, { maximumFractionDigits: 0 })} ms)`;
  return s;
}

/** Add parent/depth links and find the hottest self-time value (used for heat colours). */
export function prepare(tree) {
  let maxSelf = 1;
  let maxDepth = 0;
  (function walk(n, parent, depth) {
    n.parent = parent;
    n.depth = depth;
    if (n.s > maxSelf) maxSelf = n.s;
    if (depth > maxDepth) maxDepth = depth;
    for (const c of n.c) walk(c, n, depth + 1);
  })(tree, null, 0);
  return { root: tree, maxSelf, maxDepth };
}

export function pathOf(node) {
  const p = [];
  for (let x = node; x && x.parent; x = x.parent) p.unshift(nodeKey(x));
  return p;
}

export function resolvePath(root, path) {
  let n = root;
  for (const k of path) {
    n = n.c.find((c) => nodeKey(c) === k);
    if (!n) return null;
  }
  return n;
}

/** Regex search over function and file names. Returns the matching nodes and the share they cover. */
export function findMatches(root, query) {
  const q = query.trim();
  if (!q) return null;
  let re;
  try {
    re = new RegExp(q, "i");
  } catch {
    return { invalid: true, nodes: new Set(), total: 0 };
  }
  const nodes = new Set();
  let total = 0;
  (function walk(n, inside) {
    const m = re.test(n.n) || re.test(n.f);
    if (m) {
      nodes.add(n);
      if (!inside) total += n.v; // do not double count nested matches
    }
    for (const c of n.c) walk(c, inside || m);
  })(root, false);
  return { invalid: false, nodes, total };
}

/** Top functions by self time (same function at different call sites is added up). */
export function hottest(root, limit = 15) {
  const agg = new Map();
  (function walk(n) {
    if (n.s > 0 && n !== root) {
      const k = `${n.n}\u0001${n.f}`;
      const a = agg.get(k) || { n: n.n, f: n.f, l: n.l, s: 0 };
      a.s += n.s;
      agg.set(k, a);
    }
    for (const c of n.c) walk(c);
  })(root);
  return [...agg.values()].sort((a, b) => b.s - a.s).slice(0, limit);
}

export const escapeRegex = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// ---- colours -----------------------------------------------------------
const hash = (s) => {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return Math.abs(h);
};

export function colourOf(n, mode, maxSelf) {
  if (n.f === "<task>" || n.n.startsWith("thread ")) return "hsl(215 22% 70%)"; // structural frames
  if (mode === "name") {
    const h = hash(n.n);
    return `hsl(${h % 50} 80% ${58 + ((h >> 6) % 12)}%)`;
  }
  const t = Math.sqrt(n.s / maxSelf);
  return `hsl(${Math.round(48 - 46 * t)} 85% ${Math.round(68 - 20 * t)}%)`;
}
