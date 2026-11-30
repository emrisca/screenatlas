---
name: screenatlas-design-critique
description: Produce an evidence-based design critique using selected ScreenAtlas metadata and explicitly supplied screenshot images.
---

# Critique a design

Establish the user's goal and retrieve relevant catalog metadata with the connected read-only tools. Cite catalog IDs as `[ScreenAtlas #12]`; they identify entries in the selected catalog while those entries exist, not permanent global references.

Example calls (the query and IDs are illustrative):

```json
search_screens {"query":"onboarding","limit":20}
get_screen {"screenshot_id":12}
compare_metadata {"screenshot_ids":[12,34]}
```

ScreenAtlas supplies metadata and IDs only. Do not infer visual layout, legibility, accessibility, colors, or interaction behavior from metadata. If the user has not explicitly provided corresponding images through an image-capable harness, stop at a metadata-based reference summary and explain that visual critique requires viewable images identified by screenshot ID. Do not independently retrieve, upload, or transfer images.

If the user supplies viewable images and maps them to IDs, separate visible observations from design inferences and recommendations. Cite the applicable IDs next to each claim, identify uncertainty, and avoid declaring accessibility conformance or interactive behavior from a still image. If the image-to-ID mapping is unclear, treat it as unverified and do not attribute visual claims to a catalog entry.
