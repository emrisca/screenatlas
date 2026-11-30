import { useMemo, useState } from "react";
import { filterFacetList } from "../catalogUtils";
import type { Facets } from "../types";

interface SidebarProps {
  facets: Facets;
  total: number;
  shownCount: number;
  hasActiveFilters: boolean;
  appFilter: string;
  platformFilter: string;
  flowFilter: string;
  tagFilter: string;
  compareCount: number;
  comparing: boolean;
  onSelectApp: (value: string) => void;
  onSelectPlatform: (value: string) => void;
  onSelectFlow: (value: string) => void;
  onSelectTag: (value: string) => void;
  onResetFilters: () => void;
  onToggleCompare: () => void;
  onClearCompare: () => void;
}

export function Sidebar({
  facets,
  total,
  shownCount,
  hasActiveFilters,
  appFilter,
  platformFilter,
  flowFilter,
  tagFilter,
  compareCount,
  comparing,
  onSelectApp,
  onSelectPlatform,
  onSelectFlow,
  onSelectTag,
  onResetFilters,
  onToggleCompare,
  onClearCompare,
}: SidebarProps) {
  const [appNeedle, setAppNeedle] = useState("");
  const [tagNeedle, setTagNeedle] = useState("");

  const filteredApps = useMemo(
    () => filterFacetList(facets.apps, appNeedle),
    [facets.apps, appNeedle]
  );
  const filteredTags = useMemo(
    () => filterFacetList(facets.tags, tagNeedle),
    [facets.tags, tagNeedle]
  );

  return (
    <aside className="sidebar" aria-label="Library facets">
      <div className="sidebar-scroll">
        <div className="sidebar-section">
          <button
            type="button"
            className={`facet-item ${!hasActiveFilters && !comparing ? "active" : ""}`}
            onClick={onResetFilters}
          >
            <span className="facet-label">All Screens</span>
            <span className="facet-count">{total}</span>
          </button>

          {compareCount > 0 && (
            <div style={{ display: "flex", gap: "4px", paddingTop: "2px" }}>
              <button
                type="button"
                className={`facet-item ${comparing ? "active" : ""}`}
                onClick={onToggleCompare}
                disabled={compareCount < 2}
                title={compareCount < 2 ? "Select at least 2 screens to compare" : undefined}
              >
                <span className="facet-label">Compare queue</span>
                <span className="facet-count">{compareCount}</span>
              </button>
              <button
                type="button"
                className="ghost sm"
                onClick={onClearCompare}
                title="Clear compare selection"
              >
                Clear
              </button>
            </div>
          )}
        </div>

        {facets.platforms.length > 0 && (
          <div className="sidebar-section">
            <div className="sidebar-heading">
              <span>Platforms</span>
              <span className="mono">{facets.platforms.length}</span>
            </div>
            {facets.platforms.map((platform) => {
              const active = platformFilter === platform;
              return (
                <button
                  key={platform}
                  type="button"
                  className={`facet-item ${active ? "active" : ""}`}
                  onClick={() => onSelectPlatform(active ? "" : platform)}
                >
                  <span className="facet-label">{platform}</span>
                </button>
              );
            })}
          </div>
        )}

        {facets.flows.length > 0 && (
          <div className="sidebar-section">
            <div className="sidebar-heading">
              <span>Flows</span>
              <span className="mono">{facets.flows.length}</span>
            </div>
            <div className="facet-list-scroll">
              {facets.flows.map((flow) => {
                const active = flowFilter === flow;
                return (
                  <button
                    key={flow}
                    type="button"
                    className={`facet-item ${active ? "active" : ""}`}
                    onClick={() => onSelectFlow(active ? "" : flow)}
                  >
                    <span className="facet-label">{flow}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        <div className="sidebar-section">
          <div className="sidebar-heading">
            <span>Apps</span>
            <span className="mono">{facets.apps.length}</span>
          </div>
          {facets.apps.length > 8 && (
            <input
              type="search"
              className="sidebar-filter-input"
              placeholder={`Filter ${facets.apps.length} apps…`}
              value={appNeedle}
              onChange={(e) => setAppNeedle(e.target.value)}
            />
          )}
          <div className="facet-list-scroll">
            {filteredApps.map((app) => {
              const active = appFilter === app;
              return (
                <button
                  key={app}
                  type="button"
                  className={`facet-item ${active ? "active" : ""}`}
                  onClick={() => onSelectApp(active ? "" : app)}
                  title={app}
                >
                  <span className="facet-label">{app}</span>
                </button>
              );
            })}
            {filteredApps.length === 0 && (
              <div className="subtle" style={{ padding: "4px 8px", fontSize: "11.5px" }}>
                No matching apps
              </div>
            )}
          </div>
        </div>

        <div className="sidebar-section">
          <div className="sidebar-heading">
            <span>Tags</span>
            <span className="mono">{facets.tags.length}</span>
          </div>
          {facets.tags.length > 10 && (
            <input
              type="search"
              className="sidebar-filter-input"
              placeholder={`Filter ${facets.tags.length} tags…`}
              value={tagNeedle}
              onChange={(e) => setTagNeedle(e.target.value)}
            />
          )}
          {filteredTags.length > 0 ? (
            <div className="tag-cloud">
              {filteredTags.map((tag) => {
                const active = tagFilter === tag;
                return (
                  <button
                    key={tag}
                    type="button"
                    className={`tag-chip ${active ? "active" : ""}`}
                    onClick={() => onSelectTag(active ? "" : tag)}
                  >
                    {tag}
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="subtle" style={{ padding: "4px 8px", fontSize: "11.5px" }}>
              {facets.tags.length === 0 ? "No tags yet" : "No matching tags"}
            </div>
          )}
        </div>
      </div>

      <div className="sidebar-footer">
        <span className="mono subtle" style={{ fontSize: "11px", alignSelf: "center", flex: 1 }}>
          {shownCount}/{total} shown
        </span>
        {hasActiveFilters && (
          <button type="button" className="sm" onClick={onResetFilters}>
            Reset
          </button>
        )}
      </div>
    </aside>
  );
}
