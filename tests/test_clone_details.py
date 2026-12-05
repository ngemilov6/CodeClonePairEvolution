import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from clone_details import _parse_pairs, build_payload, classify_clone_type


class CloneDetailsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.production_dir = Path(self.temp_dir.name) / "production"
        self.production_dir.mkdir()
        (self.production_dir / "First.java").write_text(
            "class First {\n    void run() {\n        work();\n    }\n}\n",
            encoding="utf-8",
        )
        (self.production_dir / "Second.java").write_text(
            "class Second {\n    void run() {\n        work();\n    }\n}\n",
            encoding="utf-8",
        )
        self.xml_path = Path(self.temp_dir.name) / "pairs.xml"
        root = ET.Element("clones")
        clone = ET.SubElement(root, "clone", nlines="3")
        ET.SubElement(
            clone,
            "source",
            file=str(self.production_dir / "First.java"),
            startline="2",
            endline="4",
        )
        ET.SubElement(
            clone,
            "source",
            file=str(self.production_dir / "Second.java"),
            startline="2",
            endline="4",
        )
        ET.ElementTree(root).write(self.xml_path, encoding="unicode")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_parse_pairs_reads_commit_source_ranges(self):
        pairs = _parse_pairs(self.xml_path, self.production_dir, "abc1234")

        self.assertEqual(len(pairs), 1)
        first, second = pairs[0]
        self.assertEqual(first["file"], "First.java")
        self.assertEqual((first["start"], first["end"]), (2, 4))
        self.assertEqual(first["code"], "    void run() {\n        work();\n    }\n")
        self.assertEqual(second["file"], "Second.java")

    def test_payload_deduplicates_code_and_keeps_overlapping_types(self):
        first, second = _parse_pairs(self.xml_path, self.production_dir, "abc1234")[0]
        payload = build_payload(
            [
                {
                    "nr": 1,
                    "sha": "abc1234",
                    "pairs": [
                        {"copies": [first, second], "types": ["Type 1", "Type 3-1"]}
                    ],
                }
            ]
        )

        self.assertEqual(payload["pairCount"], 1)
        self.assertEqual(payload["analyzedCommits"], 1)
        self.assertEqual(len(payload["snippets"]), 1)
        pair = payload["commits"][0]["pairs"][0]
        self.assertEqual(pair["category"], "Type-1")
        self.assertEqual(len(pair["copies"]), 2)

    def test_clone_type_precedence_keeps_tabs_exclusive(self):
        examples = (
            (["Type 1", "Type 3-1"], "Type-1"),
            (["Type 2", "Type 3-2"], "Type-2"),
            (["Type 3-1", "Type 3-2"], "Type3-a"),
            (["Type 3-2"], "Type3-b"),
        )
        for detected, expected in examples:
            with self.subTest(detected=detected):
                self.assertEqual(classify_clone_type(detected), expected)

    def test_parse_pairs_rejects_ranges_outside_production_tree(self):
        xml_path = Path(self.temp_dir.name) / "outside.xml"
        root = ET.Element("clones")
        clone = ET.SubElement(root, "clone")
        ET.SubElement(
            clone, "source", file="/outside/First.java", startline="1", endline="1"
        )
        ET.SubElement(
            clone,
            "source",
            file=str(self.production_dir / "Second.java"),
            startline="1",
            endline="1",
        )
        ET.ElementTree(root).write(xml_path, encoding="unicode")

        with self.assertRaisesRegex(ValueError, "outside the production tree"):
            _parse_pairs(xml_path, self.production_dir, "abc1234")


if __name__ == "__main__":
    unittest.main()
