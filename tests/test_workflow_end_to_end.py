"""Scripted synthetic reference checks, not a model or harness evaluation."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unittest

from screenatlas.library import init_catalog


SDK_AVAILABLE = importlib.util.find_spec("mcp") is not None
if SDK_AVAILABLE:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def scripted_reference_answer(records, image_evidence=None):
    """Fixture oracle only: image descriptions are supplied test data, not observations."""
    ids = {record["id"] for record in records}
    metadata = [f"Catalog metadata: {record['screen']} [ScreenAtlas #{record['id']}]" for record in records]
    if image_evidence is None or set(image_evidence) != ids:
        return metadata + ["Visual evidence missing or mapping ambiguous; pixels not inspected."]
    visual = [f"Simulated supplied visual observation: {image_evidence[i]} [ScreenAtlas #{i}]" for i in sorted(ids)]
    return metadata + visual + ["Inference: these patterns may support the task; effectiveness is unverified."]


@unittest.skipUnless(SDK_AVAILABLE, "optional MCP SDK is not installed")
class WorkflowEndToEndTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "synthetic"
        self.root.mkdir()
        init_catalog(self.root)
        self.catalog = self.root / "catalog.sqlite3"
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO screenshots VALUES (?, ?, ?)", [(12, "screens/one.png", "a"), (34, "screens/two.png", "b"), (50, "screens/three.png", "c")])
            db.executemany("INSERT INTO screenshot_metadata (screenshot_id, screen, notes) VALUES (?, ?, ?)",
                           [(12, "checkout summary", "checkout cart"), (34, "checkout payment", "checkout pay"), (50, "profile", "account settings")])

    async def test_scripted_reference_comparison_and_critique(self):
        # Prompts express representative tasks; no model receives or executes them.
        cases = [
            ("reference search", "Find checkout references", "screenatlas-reference-search"),
            ("pattern comparison", "Compare checkout patterns", "screenatlas-pattern-comparison"),
            ("design critique", "Critique checkout references", "screenatlas-design-critique"),
        ]
        before = self.catalog.read_bytes()
        params = StdioServerParameters(command=sys.executable,
            args=["-B", "-m", "screenatlas.mcp_server", str(self.root)], cwd=ROOT)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                self.assertIn("search_screens", {tool.name for tool in (await client.list_tools()).tools})
                for label, prompt, skill in cases:
                    with self.subTest(workflow=label, prompt=prompt):
                        guide = (ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
                        self.assertIn("search_screens", guide)
                        self.assertIn("[ScreenAtlas #12]", guide)
                        self.assertIn("metadata", guide.lower())
                        self.assertIn("explicitly", guide.lower())
                        self.assertIn("image", guide.lower())
                        search = await client.call_tool("search_screens", {"query": "checkout", "limit": 20})
                        self.assertFalse(search.isError)
                        self.assertEqual(search.structuredContent["total"], 2)
                        self.assertEqual([entry["id"] for entry in search.structuredContent["screenshots"]], [12, 34])
                        if label == "reference search":
                            detail = await client.call_tool("get_screen", {"screenshot_id": 12})
                            self.assertFalse(detail.isError)
                            records = [detail.structuredContent]
                        else:
                            compared = await client.call_tool("compare_metadata", {"screenshot_ids": [34, 12]})
                            self.assertFalse(compared.isError)
                            records = compared.structuredContent["screenshots"]
                        self.assertTrue(all("relative_path" not in record for record in records))
                        answer = scripted_reference_answer(records)
                        citations = [int(value) for line in answer for value in re.findall(r"\[ScreenAtlas #(\d+)\]", line)]
                        self.assertEqual(citations, [record["id"] for record in records])
                        self.assertIn("pixels not inspected", answer[-1])
                        self.assertFalse(any("visual observation:" in line for line in answer))

                compared = await client.call_tool("compare_metadata", {"screenshot_ids": [12, 34]})
                records = compared.structuredContent["screenshots"]
                # No images are transferred or decoded; these strings stand in for
                # explicitly supplied, ID-mapped evidence in the scripted oracle.
                supplied = {12: "synthetic screen A", 34: "synthetic screen B"}
                answer = scripted_reference_answer(records, supplied)
                visuals = [line for line in answer if line.startswith("Simulated supplied visual observation:")]
                self.assertEqual(len(visuals), 2)
                self.assertIn("[ScreenAtlas #12]", visuals[0])
                self.assertIn("[ScreenAtlas #34]", visuals[1])
                self.assertIn("Inference:", answer[-1])
                for evidence in ({12: "unmapped second image"}, {12: "image", 99: "wrong ID"}, {}):
                    answer = scripted_reference_answer(records, evidence)
                    self.assertIn("mapping ambiguous", answer[-1])
                    self.assertFalse(any("visual observation:" in line for line in answer))
                missing = await client.call_tool("get_screen", {"screenshot_id": 999})
                self.assertTrue(missing.isError)
                self.assertIn("unknown screenshot ID", missing.content[0].text)
                missing_compare = await client.call_tool("compare_metadata", {"screenshot_ids": [12, 999]})
                self.assertTrue(missing_compare.isError)
                self.assertIn("unknown screenshot IDs", missing_compare.content[0].text)
        self.assertEqual(self.catalog.read_bytes(), before)
