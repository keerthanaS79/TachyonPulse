import { useEffect, useState } from "react";
import { addStacks, copyTree, emptyTree } from "../lib/live.js";
import { prepare } from "../lib/tree.js";

/**
 * Follows /ws/live. Returns null until the first samples arrive. Turning it off
 * pauses: the last graph stays. Reconnecting starts again from a server snapshot.
 */
export function useLiveStream({ enabled, hideIdle }) {
  const [state, setState] = useState(null);

  useEffect(() => {
    if (!enabled) return undefined;
    let socket;
    let retry;
    let stopped = false;
    let tree = emptyTree();

    const connect = () => {
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      socket = new WebSocket(`${scheme}://${location.host}/ws/live`);
      socket.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        if (msg.type === "snapshot") tree = emptyTree();
        else if (!msg.stacks.length && !msg.ended) return; // heartbeat: nothing to redraw
        addStacks(tree, msg.stacks, hideIdle);
        if (!tree.v) return;
        setState({
          status: "ready",
          ...prepare(copyTree(tree)),
          generated: msg.ended ? `target exited ${msg.time}` : `updated ${msg.time}`,
        });
      };
      socket.onclose = () => {
        if (!stopped) retry = setTimeout(connect, 2000);
      };
    };
    connect();

    return () => {
      stopped = true;
      clearTimeout(retry);
      socket.close();
    };
  }, [enabled, hideIdle]);

  return state;
}