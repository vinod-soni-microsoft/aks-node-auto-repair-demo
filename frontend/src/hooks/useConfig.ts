import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { AppConfig } from "../types";

/** Loads /api/config, retrying until the backend answers. */
export function useConfig() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      try {
        const c = await api.config();
        if (disposed) return;
        setConfig(c);
        setError(null);
        timer = setTimeout(load, 30_000);
      } catch (e) {
        if (disposed) return;
        setError(e instanceof Error ? e.message : String(e));
        timer = setTimeout(load, 5_000);
      }
    };
    void load();
    return () => {
      disposed = true;
      if (timer) clearTimeout(timer);
    };
  }, []);

  return { config, error };
}
