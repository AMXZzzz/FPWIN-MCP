"""PMX preview of a single F385 write spanning consecutive positioning tables."""

import unittest

from fpwin_mcp.new_project import plan
from fpwin_mcp.pmx_usage import runtime_impact


class PmxUsage18Tests(unittest.TestCase):
    def test_movement_sources_are_matched_to_the_edited_table(self):
        _, project = plan(
            dict(
                channels={"0": True},
                definitions=[
                    dict(
                        kind="DUT",
                        name="Moves",
                        variables=[
                            dict(name="MoveA", type="DINT"),
                            dict(name="Gap", type="ARRAY [0..7] OF WORD"),
                            dict(name="MoveB", type="DINT"),
                        ],
                    ),
                    dict(
                        kind="PRG",
                        name="Main",
                        variables=[dict(name="cfg", type="Moves")],
                        code="F385_Positioning_WriteData(0, Adr_Of_Var(cfg), 12, 3, 6);",
                    ),
                ],
            )
        )
        for tables, expected in (
            ((1,), ["MoveA"]),
            ((2,), ["MoveB"]),
            ((1, 2), ["MoveA", "MoveB"]),
        ):
            with self.subTest(tables=tables):
                settings = {f"pmx:CH0.table{i}.movement": 1 for i in tables}
                (hit,) = runtime_impact(project, settings)["possible_overrides"]
                self.assertEqual([m["source_member"] for m in hit["source_fields"]], expected)
