---
name: screenatlas-pattern-comparison
description: Compare selected ScreenAtlas references using catalog metadata and, when explicitly supplied, their screenshot pixels.
---

# Compare references

Find candidates with `search_screens`, or use IDs selected by the user. Compare 2–20 distinct positive IDs with `compare_metadata`; it returns catalog records in ID order, not an automated visual analysis.

Example calls (IDs are examples):

```json
search_screens {"query":"checkout","limit":20}
compare_metadata {"screenshot_ids":[12,34]}
```

The default server returns no image paths or bytes; when it exposes `get_screen_image` (started with `--allow-images`), you may request the selected IDs and compare the returned images. Otherwise, when the user has not explicitly supplied viewable images through the harness with an ID-to-image mapping, compare only returned metadata, cite each source as `[ScreenAtlas #12]`, and say visual patterns cannot be assessed. Metadata labels and notes are user-entered descriptions, not verified observations of pixels.

When images are explicitly supplied and the harness can display them, cite the relevant ID for each observation, describe visible patterns separately from interpretation, and identify uncertainty or differing coverage. Do not infer behavior, accessibility, or design intent solely from a still image. If an ID is missing, a tool errors, or the image-to-ID mapping is unclear, report the limitation instead of inventing a comparison. IDs are local to the selected catalog and refer to existing entries, not permanent global identifiers.
