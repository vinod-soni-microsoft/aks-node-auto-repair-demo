import { createContext, useContext } from "react";
import type { DashboardState } from "./hooks/useDashboard";
import type { ViewId } from "./hooks/useHashView";
import type { AppConfig, Mode } from "./types";

export interface AppContextValue {
  mode: Mode;
  setMode: (m: Mode) => void;
  config: AppConfig | null;
  configError: string | null;
  dash: DashboardState;
  navigate: (v: ViewId) => void;
}

export const AppContext = createContext<AppContextValue | null>(null);

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside AppContext.Provider");
  return ctx;
}
