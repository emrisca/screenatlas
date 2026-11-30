---
name: screenatlas-reference-search
description: Find and cite candidate references from a connected ScreenAtlas catalog using its read-only MCP tools.
---

# Find references

Use the connected ScreenAtlas server for the library the user selected. Discover its tools through the harness; names may be prefixed by the harness. `search_screens` uses a case-insensitive literal substring, not a full-text expression. It returns at most `limit` records in ID order, with a `total` count. The default limit is 20 and the maximum is 100; if `total` exceeds the returned count, say the results are incomplete and refine the query. There is no search pagination in this interface.

Example tool calls (arguments are JSON; terms and IDs are examples, not evidence):

```json
search_screens {"query":"checkout","limit":20}
get_screen {"screenshot_id":12}
list_facets {}
```

Use returned metadata to select relevant candidates and identify each with its local screenshot ID, for example `[ScreenAtlas #12]`. Attribute descriptions to catalog metadata and distinguish them from inferences. IDs refer to entries in the selected catalog while those entries exist; do not assume they are globally unique or survive removal and reimport.

The default server supplies metadata and IDs, not image paths or image bytes. If the server exposes `get_screen_image` (started with `--allow-images`), you may call it for IDs the user selected; that returned image is then visible to you. Otherwise, do not claim to have viewed a screenshot on metadata alone. If the user explicitly supplies an image through a supported image-capable harness and identifies the corresponding catalog ID, visually inspect only what was supplied; otherwise stop at metadata and state that pixels were not inspected. Do not transfer images or access local files on your own initiative.
