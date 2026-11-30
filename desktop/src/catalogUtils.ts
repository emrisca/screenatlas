export function normalizeUrl(raw: string): string | null {
  const value = raw.trim();
  if (!value) return null;
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(value) ? value : `https://${value}`;
  try {
    const parsed = new URL(withScheme);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    return parsed.href;
  } catch {
    return null;
  }
}

export function extractHost(rawUrl?: string | null): string | null {
  if (!rawUrl) return null;
  try {
    const parsed = new URL(rawUrl);
    return parsed.hostname.replace(/^www\./i, "") || null;
  } catch {
    return null;
  }
}

export function folderBasename(path?: string | null): string {
  if (!path) return "No library";
  const trimmed = path.replace(/[\\/]+$/, "");
  if (!trimmed) return path;
  const parts = trimmed.split(/[\\/]/);
  return parts[parts.length - 1] || trimmed;
}

export function formatDimensions(width?: number | null, height?: number | null): string {
  if (!width || !height) return "—";
  return `${width}×${height}`;
}

export function isTallCapture(width?: number | null, height?: number | null): boolean {
  if (!width || !height || width <= 0) return false;
  return height / width > 1.65;
}

export function formatShortDate(iso?: string | null): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toISOString().slice(0, 10);
}

export function filterFacetList(items: readonly string[], query: string): string[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [...items];
  return items.filter((item) => item.toLowerCase().includes(needle));
}

export function stepSelection(
  orderedIds: readonly number[],
  currentId: number | null,
  delta: -1 | 1
): number | null {
  if (orderedIds.length === 0) return null;
  if (currentId === null) {
    return delta > 0 ? orderedIds[0] : orderedIds[orderedIds.length - 1];
  }
  const index = orderedIds.indexOf(currentId);
  if (index === -1) return orderedIds[0];
  const nextIndex = Math.max(0, Math.min(orderedIds.length - 1, index + delta));
  return orderedIds[nextIndex];
}
