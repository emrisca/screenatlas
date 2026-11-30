export interface ScreenPage<T> {
  screens: T[];
  total: number;
}

/**
 * Hide rows whose deletion is still finishing in the background, and keep the
 * total in step with what the server reported. Applying the same pending set to
 * repeated refreshes is idempotent, so a poll that runs mid-delete cannot bring
 * an optimistically removed row back.
 */
export function withPendingRemovals<T extends { id: number }>(
  page: ScreenPage<T>,
  pending: ReadonlySet<number>
): ScreenPage<T> {
  if (pending.size === 0) return page;
  const screens = page.screens.filter((screen) => !pending.has(screen.id));
  const hidden = page.screens.length - screens.length;
  return { screens, total: Math.max(0, page.total - hidden) };
}
