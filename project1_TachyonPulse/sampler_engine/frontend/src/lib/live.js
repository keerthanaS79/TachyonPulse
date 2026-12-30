const newNode = (n, f, l) => ({ n, f, l, v: 0, s: 0, c: [], kids: new Map() });

export const emptyTree = () => newNode("all", "", 0);

function parseFrame(part) {
  if (part.startsWith("tid:")) return [`thread ${part.slice(4)}`, "", 0];
  const b = part.lastIndexOf(":");
  const a = part.lastIndexOf(":", b - 1);
  const line = Number(part.slice(b + 1));
  if (a < 0 || b < 0 || !Number.isInteger(line)) return [part, "", 0];
  return [part.slice(a + 1, b), part.slice(0, a), line];
}

const isIdle = (part) => {
  const [name, file] = parseFrame(part);
  return file.endsWith("selectors.py") && name.toLowerCase().includes("select");
};

export function addStacks(root, stacks, hideIdle) {
  for (const [stack, count] of stacks) {
    const parts = stack.split(";");
    if (hideIdle && isIdle(parts[parts.length - 1])) continue;
    let node = root;
    node.v += count;
    for (const part of parts) {
      let child = node.kids.get(part);
      if (!child) {
        child = newNode(...parseFrame(part));
        node.kids.set(part, child);
        // keep siblings sorted by name so frames do not jump around between updates
        let i = node.c.length;
        while (i > 0 && node.c[i - 1].n > child.n) i--;
        node.c.splice(i, 0, child);
      }
      child.v += count;
      node = child;
    }
    node.s += count;
  }
}

/** A fresh copy, so React sees a new object and redraws. */
export const copyTree = ({ n, f, l, v, s, c }) => ({ n, f, l, v, s, c: c.map(copyTree) });
