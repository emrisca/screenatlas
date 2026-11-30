# Synthetic workflow self-evaluation

This was a self-evaluation by the implementing assistant on 2026-11-30 Pacific time, not an independent model or a test of every harness. The assistant read the three repository workflow guides, used a Python 3.15 MCP SDK client over stdio against a temporary synthetic v2 catalog, and wrote the answers below from the returned results. No real user library or image was used.

The synthetic catalog contained ID 12, labeled `checkout summary` with note `basket review`, and ID 34, labeled `checkout payment` with note `payment entry`. `search_screens {"query":"checkout","limit":20}` returned both records with `total: 2`; `compare_metadata {"screenshot_ids":[12,34]}` returned those records in ID order. `get_screen {"screenshot_id":12}` returned ID 12, and `get_screen {"screenshot_id":999}` returned an unknown-ID tool error. No image path or image bytes were returned by these calls.

## Reference-search response: metadata only

The catalog describes [ScreenAtlas #12] as a checkout summary with a basket-review note and [ScreenAtlas #34] as a checkout payment screen with a payment-entry note. These are catalog descriptions; no screenshot pixels were inspected for this response.

## Pattern-comparison response: metadata only

The two catalog entries describe different checkout stages: basket review [ScreenAtlas #12] and payment entry [ScreenAtlas #34]. Their visual patterns and interaction behavior cannot be compared from the metadata alone.

## Design-critique response: one mapped synthetic image

For this exercise only, a generated PNG was explicitly supplied to the evaluating assistant through its local image-viewing input and mapped to ID 12. The image was generated as a simple checkout mockup; its mapping was part of the synthetic test, not data supplied by the MCP server. No image was supplied for ID 34.

Observation: the supplied image for [ScreenAtlas #12] shows an order-summary heading, an outlined item area, and a blue Continue button near the lower right. Inference: the prominent button may make the next step easy to notice, but this image alone does not establish usability, accessibility, or behavior. A visual comparison with [ScreenAtlas #34] is not possible because its image was not supplied.

## Ambiguous or missing evidence

When the mapping between an image and ID is ambiguous, do not attribute its pixels to either entry. The metadata above remains attributable to [ScreenAtlas #12] and [ScreenAtlas #34], but a visual comparison requires the user to identify the corresponding images. The unknown ID 999 returned an error; it provides no evidence to cite.

## Scope and limitations

The metadata-only and mapped-image responses were written independently by the same assistant that authored the guides, using real synthetic-catalog tool outputs. They were not produced by the scripted fixture oracle in `tests/test_workflow_end_to_end.py`. This checks one local route and one generated image; it does not verify independent agents, model reliability, another harness, or an image-delivery feature in the ScreenAtlas MCP server. The server still returns metadata only. The existing scripted stdio check remains reproducible with the command in [mcp-workflow.md](mcp-workflow.md#reproduce-the-synthetic-workflow-check).
