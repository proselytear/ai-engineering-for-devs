"""Check the self-contained worked examples and diagrams."""
import json
from pathlib import Path
import re
import unittest
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "guide"


class ChangeGuide(unittest.TestCase):
    def test_examples(self):
        record = json.loads((GUIDE / "example.json").read_text())
        rates = record["rates_per_1000"]
        costs = [sum(step[k] * price for k, price in rates.items()) / 1000
                 for step in record["calls"]]
        self.assertEqual(costs, [5, 2])
        self.assertEqual(sum(r["accepted"] for r in record["calls"]), 1)
        total = sum(costs) + record["labor"] + record["checks_and_infrastructure"]
        self.assertEqual(total, record["expected_total"])
        remaining = record["limit"] - sum(record["parallel"]) - record["retry"] - record["combined_test"]
        self.assertEqual(remaining, record["remaining"])
        self.assertGreater(sum(record["parallel"]) * 2, record["limit"])

    def test_illustrations(self):
        text = (GUIDE / "README.md").read_text()
        names = re.findall(r'\]\(figures/([0-9.]+)\.svg\)', text)
        self.assertEqual(len(set(names)), 8)
        for name in names:
            svg = GUIDE / "figures" / (name + ".svg")
            root = ElementTree.parse(svg).getroot()
            self.assertTrue(root.findtext("{*}desc"))
            self.assertFalse(root.findall(".//{*}script"))
            png = svg.with_suffix(".png").read_bytes()
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(int.from_bytes(png[16:20], "big"), int(root.attrib["width"]))
            self.assertEqual(int.from_bytes(png[20:24], "big"), int(root.attrib["height"]))


if __name__ == "__main__":
    unittest.main()
