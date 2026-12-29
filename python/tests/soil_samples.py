"""Soil reports for the tests of more than one program."""

from __future__ import annotations

import json


def soil_text(n: int = 8, depth: int = 30000) -> str:
    """One borehole BH-1 of silty sand with SPT N = ``n`` every 1.5 m down to ``depth``."""
    return json.dumps(
        {
            "schema": "saengine.soilReport/1",
            "boreholes": [
                {
                    "id": "BH-1",
                    "x": 0,
                    "y": 0,
                    "waterTable": 2000,
                    "depth": depth,
                    "layers": [
                        {
                            "top": 0,
                            "bottom": depth,
                            "description": "Silty fine sand",
                            "soilType": "sand",
                            "unitWeight": 18,
                            "finesContent": 20,
                        }
                    ],
                    "spt": [{"depth": d, "N": n} for d in range(1500, depth + 1, 1500)],
                }
            ],
        }
    )
