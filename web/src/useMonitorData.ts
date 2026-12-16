import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, monitorApiUrl } from "./api";
import { demo, type Dashboard } from "./types";
export function useMonitorData() {
  const client = useQueryClient();
  const [connected, setConnected] = useState(false),
    [failed, setFailed] = useState(false);
  const [tick, setTick] = useState(Date.now);
  const query = useQuery({
    queryKey: ["dashboard"],
    queryFn: ({ signal }) => api<Dashboard>("/dashboard", { signal }),
    retry: 1,
    refetchInterval: demo ? false : connected ? 120000 : 20000,
    staleTime: 8000,
  });
  useEffect(() => {
    if (demo) return;
    let stream: EventSource | undefined;
    let expected = "";
    const stop = () => {
      stream?.close();
      stream = undefined;
      setConnected(false);
    };
    function start() {
      if (document.hidden) {
        stop();
        return;
      }
      if (stream || !window.EventSource) return;
      stream = new EventSource(monitorApiUrl("/events"), {
        withCredentials: true,
      });
      stream.onopen = () => setConnected(true);
      stream.onerror = () => setConnected(false);
      stream.addEventListener("health", (e) =>
        setFailed(Boolean(JSON.parse(e.data).failed)),
      );
      stream.addEventListener("snapshot", async (e) => {
        setFailed(false);
        const id = JSON.parse(e.data).snapshot_id;
        if (!id) return;
        expected = id;
        if (client.isFetching({ queryKey: ["dashboard"] }))
          await client.refetchQueries(
            { queryKey: ["dashboard"] },
            { cancelRefetch: false },
          );
        if (
          stream &&
          expected === id &&
          client.getQueryData<Dashboard>(["dashboard"])?.snapshot_id !== id
        )
          void client.invalidateQueries({ queryKey: ["dashboard"] });
      });
    }
    start();
    const timer = setInterval(() => setTick(Date.now()), 10000);
    document.addEventListener("visibilitychange", start);
    return () => {
      stop();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", start);
    };
  }, [client]);
  const data = query.data;
  const stale =
    !!data &&
    (failed ||
      query.isError ||
      tick - Date.parse(data.generated_at) > data.interval_s * 2000);
  return { ...query, stale, connected };
}
