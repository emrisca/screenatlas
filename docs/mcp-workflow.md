# ScreenAtlas MCP tools and workflow

The optional server serves one library chosen at process startup through local MCP stdio. See the [README](../README.md#optional-local-mcp-server) for generic launch settings and snapshot restrictions. Tool names below are server names; a harness may add its own prefix. No tool accepts a library path. The server returns catalog metadata, not image paths or image bytes, and never opens screenshot files for these tools.

## Tool contracts

Inputs are JSON objects. The SDK advertises the input schemas below and an object output schema for each tool; the current output schemas permit additional properties and do not describe individual result fields. Actual result fields are documented here. Calls return structured content; clients may also expose its text representation. All tools are read-only.

| Tool | Input schema and behavior | Structured result |
| --- | --- | --- |
| `search_screens` | Required `query`: string; optional `limit`: integer 1–100, default 20. Matches a case-insensitive literal substring across path and available metadata, tags and provenance. An empty string matches all entries with a string field. It is not FTS syntax. | `screenshots`: up to `limit` records in ascending ID order; `total`: count of all matches before the limit. No offset, cursor, or pagination is supported. If truncated, refine the query; refining does not guarantee complete enumeration. |
| `get_screen` | Required `screenshot_id`: integer at least 1. | One screenshot record. An unknown ID is an error. |
| `list_facets` | Empty object `{}`. | Arrays `apps`, `flows`, `platforms`, and `tags`, containing distinct values used by screenshots. Values are sorted by Unicode case-folded value, then original value. No pagination or result limit is provided. |
| `compare_metadata` | Required `screenshot_ids`: array of 2–20 distinct positive integers. | `screenshots`: records sorted by ID. Duplicate or unknown IDs and invalid array lengths are errors. This returns metadata for comparison; it does not visually compare images. |

A v1 screenshot record contains `id` and `sha256`. A v2 record also contains `app`, `flow`, `platform`, `screen`, `notes`, `width`, `height`, `file_type`, `tags`, and `provenance`. Metadata fields may be null; `tags` and `provenance` are arrays, possibly empty. Each provenance object has `source_url`, `captured_at`, and `notes`, each potentially null. Tags are sorted by their stored binary value; provenance records are ordered by their database ID. V1 facets are empty because v1 has no corresponding metadata tables. V1 and v2 records never include `relative_path` or image bytes.

Malformed arguments, out-of-range values, missing IDs, or catalog access and validation failures produce tool errors rather than partial results. Details vary by client and SDK. The server refuses WAL mode and journal sidecars and cannot guarantee a consistent snapshot during arbitrary concurrent in-place mutation; see the README before running it. The server takes a fresh snapshot per tool call, so completed edits between calls may change the results.

## Example workflow

The following user request, IDs, labels, and observations are fictional examples, not results from a real catalog:

> Find checkout references, compare their patterns, and cite the references.

1. The harness discovers the tools and calls `search_screens` with `{"query":"checkout","limit":20}`. Suppose it returns records 12 and 34. Check `total` for truncation and treat labels and notes as user-entered metadata.
2. The user or assistant selects the references. Call `compare_metadata` with `{"screenshot_ids":[12,34]}` and, if useful, `get_screen` with `{"screenshot_id":12}`. These calls do not send any images.
3. **Metadata-only fallback:** if the user has not provided viewable screenshots mapped to those IDs through the harness, report only the catalog descriptions. For example: “The catalog labels both references as checkout screens [ScreenAtlas #12] [ScreenAtlas #34]. Visual patterns have not been inspected.” Do not infer layout, colors, accessibility, or behavior.
4. **Image-capable route:** if the user's harness supports image input, the user can explicitly supply the screenshots and identify which image corresponds to each catalog ID using that harness's supported mechanism. The current server does not provide this route. If images are actually available to the model and the mapping is clear, the assistant can distinguish observations from inferences: “The supplied image for [ScreenAtlas #12] shows a single main action. This may focus attention on that action; its effectiveness would require testing.” This example observation is hypothetical. Do not claim to see an image from an ID or metadata alone.

### Manually supply an image

If the harness and model support image input, use the harness's existing image-input feature to supply an image you are authorized to use. Label the supplied image with its ID from the currently selected catalog. ScreenAtlas metadata calls carry no images; this is a separate, user-initiated action. For multiple images, label each one separately. Then adapt this prompt, replacing the example ID and goal:

> I am supplying an authorized image labeled ScreenAtlas #12 from my selected catalog. Please confirm that the image is visible to you and that you can associate it with #12 before describing it. Compare it with the catalog metadata for #12; cite [ScreenAtlas #12], separate visual observations from inferences, and state what cannot be determined from a still image. If you cannot see the image or the mapping is unclear, stop at metadata and say so.

The assistant should confirm actual visibility and the ID mapping before making visual claims; a filename, path, catalog result, or the user's statement alone does not establish that the model received pixels. If image input is unsupported, unavailable, or ambiguous, use the metadata-only fallback and do not imply visual inspection. Consult the harness's own instructions for its image-input feature; this project does not install, configure, or automatically send images. One generated image was inspected through a local image-viewing input in the limited [synthetic self-evaluation](workflow-live-evaluation.md); this does not establish support in other harnesses.

`[ScreenAtlas #12]` refers to the selected catalog and an entry that currently exists. IDs are not globally unique and can be reused after removal and reimport. Report missing IDs, ambiguous image mappings, and unsupported image input rather than inventing evidence. A harness lacking local MCP stdio cannot use this server directly; the guides are not a promise that every harness has been tested.

## Reproduce the synthetic workflow check

With the optional MCP SDK installed, run `python -B -m unittest tests.test_workflow_end_to_end -v` from the repository root. The check creates a temporary synthetic catalog and calls the real stdio server for representative reference, comparison, and critique scenarios. Its example answers and ID-mapped image descriptions are scripted fixture data; no model analyzes an image, and no image is transferred or decoded. This is a contract and evidence-boundary check, not an evaluation of a live model or harness following the guides.

See also the [synthetic workflow self-evaluation](workflow-live-evaluation.md), which records one assistant's actual stdio results and separately supplied synthetic image inspection, along with its limitations.
