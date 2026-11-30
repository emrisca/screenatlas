export interface Provenance {
  source_url?: string | null;
  captured_at?: string | null;
  notes?: string | null;
}

export interface ScreenRecord {
  id: number;
  relative_path: string;
  sha256: string;
  app?: string | null;
  flow?: string | null;
  platform?: string | null;
  screen?: string | null;
  notes?: string | null;
  width?: number | null;
  height?: number | null;
  file_type?: string | null;
  tags: string[];
  provenance?: Provenance[];
}

export interface Facets {
  apps: string[];
  flows: string[];
  platforms: string[];
  tags: string[];
}

export interface ScreensResponse {
  root: string;
  total: number;
  screens: ScreenRecord[];
  facets: Facets;
}

export interface AppState {
  library_root: string | null;
  gallery_port: number | null;
  capture_running: boolean;
  capture_port: number;
  repo_root: string;
}

export interface ImportResponse {
  folder: string;
  counts: Record<string, number>;
  results: Array<{ status: string; name: string; detail: string }>;
}

export interface BridgeStatus {
  running: boolean;
  port?: number;
  queued: number;
  captures: number;
  last_capture_at?: string | null;
  last_url?: string | null;
}

export interface DuplicateGroup {
  source_url: string;
  keep: number;
  remove: number[];
}

export interface DuplicateReport {
  groups: DuplicateGroup[];
  duplicates: number;
}

export interface EditFormState {
  app: string;
  flow: string;
  platform: string;
  screen: string;
  tags: string;
  notes: string;
  source_url: string;
}

export type GridDensity = "compact" | "standard" | "large";
export type PreviewMode = "scroll" | "fit";

export interface CollectItemResult {
  url: string;
  status: string;
  id?: number | null;
  error?: string | null;
}

export interface CollectProgress {
  running: boolean;
  total: number;
  processed: number;
  saved: number;
  skipped_existing: number;
  duplicates: number;
  failed: number;
  stopped: boolean;
  last_url?: string | null;
  error?: string | null;
  items?: CollectItemResult[];
}
