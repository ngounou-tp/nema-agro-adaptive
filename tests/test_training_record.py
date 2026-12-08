import unittest

from automation.training_record import (API_TOOL, drop_unproven, lineage_rows, merge_evidence, pidgin_limitation,
                                        tools_used)

LINEAGE = [
    {"kind": "uploaded", "name": "agro seed", "rows": 2202, "grade_before": None, "grade_after": None, "improvement": None},
    {"kind": "adapted", "name": "agro seed", "rows": 2202, "grade_before": "C", "grade_after": "A", "improvement": 41.0},
    {"kind": "translated", "name": "agro fr-en", "rows": 3100, "grade_before": None, "grade_after": None, "improvement": None},
]
USER_ROWS = [
    ["Seed data", "kit generators", "Synthetic examples; no real messages yet"],
    ["Forge", "Adaptive Data", "REPLACE: N fiches techniques turned into advisory Q&A pairs"],
    ["Blueprint", "Adaptive Data", "Format, grounding and pesticide-safety rules (configs/blueprint_agro.txt)"],
    ["Invent", "Adaptive Data", "REPLACE: e.g. extra Pidgin post-harvest questions"],
    ["Visualize", "Adaptive Data", "REPLACE: what you checked"],
    ["AutoScientist", "AutoScientist", "base `Qwen/Qwen3-4B-Base`; 3 of 3 iterations (run r1)"],
]


class LineageRowsTests(unittest.TestCase):
    def test_one_row_per_step_with_quality(self):
        rows = lineage_rows(LINEAGE)
        self.assertEqual([r[0] for r in rows], ["Upload", "Adapt", "Expand (translate)"])
        self.assertTrue(all(r[1] == API_TOOL for r in rows))
        self.assertIn("quality C -> A (+41%)", rows[1][2])
        self.assertIn("2202 rows", rows[0][2])

    def test_unknown_kind_is_still_reported(self):
        rows = lineage_rows([{"kind": "brand_new_kind", "name": "x", "rows": 5}])
        self.assertEqual(rows[0][0], "brand_new_kind")


class MergeEvidenceTests(unittest.TestCase):
    def test_evidence_goes_before_autoscientist_and_replaces_old_evidence(self):
        old = USER_ROWS[:-1] + [["Stale", API_TOOL, "old run"], USER_ROWS[-1]]
        merged = merge_evidence(old, lineage_rows(LINEAGE))
        names = [r[0] for r in merged]
        self.assertNotIn("Stale", names)
        self.assertEqual(names[-1], "AutoScientist")
        self.assertLess(names.index("Adapt"), names.index("AutoScientist"))

    def test_placeholder_row_superseded_by_matching_evidence(self):
        evidence = lineage_rows([{"kind": "invented", "name": "pidgin extra", "rows": 300}])
        merged = merge_evidence(USER_ROWS, evidence)
        invent = [r for r in merged if r[0] == "Invent"]
        self.assertEqual(len(invent), 1)
        self.assertEqual(invent[0][1], API_TOOL)

    def test_user_rows_are_never_modified(self):
        rows = [list(r) for r in USER_ROWS]
        merge_evidence(rows, lineage_rows(LINEAGE))
        self.assertEqual(rows, USER_ROWS)


class DropUnprovenTests(unittest.TestCase):
    def test_placeholder_rows_dropped_and_reported(self):
        kept, dropped = drop_unproven(USER_ROWS)
        self.assertEqual([r[0] for r in kept], ["Seed data", "Blueprint", "AutoScientist"])
        self.assertEqual(dropped, ["Forge", "Invent", "Visualize"])


class ToolsUsedTests(unittest.TestCase):
    def test_lists_only_tools_in_the_table(self):
        rows = merge_evidence(drop_unproven(USER_ROWS)[0], lineage_rows(LINEAGE))
        self.assertEqual(tools_used(rows), "Adaptive Data (Blueprint, Upload, Adapt, Expand (translate)) and AutoScientist")

    def test_no_adaptive_data(self):
        self.assertEqual(tools_used([["AutoScientist", "AutoScientist", "x"]]), "AutoScientist")


class PidginLimitationTests(unittest.TestCase):
    def test_pending_review_is_disclosed(self):
        self.assertIn("native speaker", pidgin_limitation({"completed": False}))

    def test_completed_review_needs_no_line(self):
        self.assertEqual(pidgin_limitation({"completed": True}), "")


if __name__ == "__main__":
    unittest.main()
