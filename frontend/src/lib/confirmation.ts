/** Exact phrase required by the contract for live-mutating experiments. */
export function expectedConfirmation(clusterName: string, targetNode: string): string {
  return `I CONFIRM ${clusterName} ${targetNode}`;
}

/** Exact, case-sensitive, no trimming of inner content (only surrounding whitespace is rejected too). */
export function isConfirmationValid(input: string, clusterName: string, targetNode: string): boolean {
  if (!clusterName || !targetNode) return false;
  return input === expectedConfirmation(clusterName, targetNode);
}
