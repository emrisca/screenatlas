import ast
import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"


class WorkflowSkillTests(unittest.TestCase):
    def test_skill_frontmatter_and_tool_examples_match_server(self):
        server = ast.parse((ROOT / "screenatlas" / "mcp_server.py").read_text(encoding="utf-8"))
        signatures = {}
        for node in ast.walk(server):
            if isinstance(node, ast.FunctionDef) and node.name in {"search_screens", "get_screen", "list_facets", "compare_metadata"}:
                names = [arg.arg for arg in node.args.args]
                required = names[:len(names) - len(node.args.defaults)]
                signatures[node.name] = (set(names), set(required))
        self.assertEqual(len(signatures), 4)
        for name in ("screenatlas-reference-search", "screenatlas-pattern-comparison", "screenatlas-design-critique"):
            with self.subTest(skill=name):
                text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
                self.assertTrue(text.startswith(f"---\nname: {name}\ndescription: "))
                self.assertIn("\n---\n", text[4:])
                examples = re.findall(r"^(search_screens|get_screen|list_facets|compare_metadata) (\{.*\})$", text, re.MULTILINE)
                self.assertTrue(examples)
                for tool, payload in examples:
                    arguments = json.loads(payload)
                    allowed, required = signatures[tool]
                    self.assertTrue(set(arguments) <= allowed, tool)
                    self.assertTrue(required <= set(arguments), tool)
                    if "limit" in arguments:
                        self.assertTrue(1 <= arguments["limit"] <= 100)
                    if "screenshot_id" in arguments:
                        self.assertGreater(arguments["screenshot_id"], 0)
                    if "screenshot_ids" in arguments:
                        ids = arguments["screenshot_ids"]
                        self.assertTrue(2 <= len(ids) <= 20 and len(ids) == len(set(ids)) and all(i > 0 for i in ids))
