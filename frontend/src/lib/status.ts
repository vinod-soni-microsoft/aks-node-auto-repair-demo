import type { NodeStatus } from "../types";

export interface StatusStyle {
  label: string;
  /** Hex used by charts and inline accents. */
  hex: string;
  /** Tailwind classes for a filled badge (accessible contrast in both themes). */
  badge: string;
  /** Tailwind class for the node-card accent border. */
  border: string;
  dot: string;
}

const STYLES: Record<NodeStatus, StatusStyle> = {
  Ready: {
    label: "Ready",
    hex: "#107c10",
    badge: "bg-green-100 text-green-900 dark:bg-green-900/40 dark:text-green-200",
    border: "border-l-green-600",
    dot: "bg-green-600",
  },
  NotReady: {
    label: "NotReady",
    hex: "#d13438",
    badge: "bg-red-100 text-red-900 dark:bg-red-900/40 dark:text-red-200",
    border: "border-l-red-600",
    dot: "bg-red-600",
  },
  Repairing: {
    label: "Repairing",
    hex: "#ca5010",
    badge: "bg-orange-100 text-orange-900 dark:bg-orange-900/40 dark:text-orange-200",
    border: "border-l-orange-600",
    dot: "bg-orange-600",
  },
  Recovered: {
    label: "Recovered",
    hex: "#0078d4",
    badge: "bg-blue-100 text-blue-900 dark:bg-blue-900/40 dark:text-blue-200",
    border: "border-l-blue-600",
    dot: "bg-blue-600",
  },
  Unknown: {
    label: "Unknown",
    hex: "#737373",
    badge: "bg-gray-200 text-gray-800 dark:bg-gray-700 dark:text-gray-200",
    border: "border-l-gray-500",
    dot: "bg-gray-500",
  },
};

/** Contract section 7: Ready green, NotReady red, Repairing orange, Recovered blue, Unknown gray. */
export function statusStyle(status: string | null | undefined): StatusStyle {
  if (status && Object.prototype.hasOwnProperty.call(STYLES, status)) {
    return STYLES[status as NodeStatus];
  }
  return STYLES.Unknown;
}
