import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { keys } from "@/api/queries";

export type LiveState = "connecting" | "live" | "offline";

/** Listens to the server's live updates and refreshes whatever is on screen when a post
 *  changes. An update is only "something changed, fetch it": missing one is harmless, and
 *  everything is fetched again whenever the stream (re)connects. */
export function useLiveUpdates(): LiveState {
  const queryClient = useQueryClient();
  const [state, setState] = useState<LiveState>("connecting");

  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource("/api/v1/events");
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: keys.posts });
      void queryClient.invalidateQueries({ queryKey: keys.summary });
    };
    source.addEventListener("ready", () => {
      setState("live");
      refresh(); // anything that happened while we were disconnected
    });
    source.addEventListener("post.changed", refresh);
    source.onerror = () => setState("offline"); // the browser retries by itself
    return () => source.close();
  }, [queryClient]);

  return state;
}
