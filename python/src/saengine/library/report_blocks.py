"""The blocks a report or worksheet is made of."""

from __future__ import annotations

from typing import Any

Block = dict[str, Any]


def p(text: str, *, strong: str = "", size: float | None = None, muted: bool = False) -> Block:
    block: Block = {"t": "p", "text": text}
    if strong:
        block["strong"] = strong
    if size:
        block["size"] = size
    if muted:
        block["muted"] = True
    return block


def pairs(rows: list[list[str]], width: str = "55%") -> Block:
    return {"t": "pairs", "rows": rows, "width": width}


def table(
    head: list[str],
    rows: list[list[str]],
    columns: list[str] | None = None,
    align: str | None = None,
    bad: list[bool] | None = None,
    size: float = 8.5,
) -> Block:
    n = len(head)
    block: Block = {
        "t": "table",
        "head": head,
        "rows": rows,
        "columns": columns or ["auto"] * n,
        "align": list(align or "l" * n),
        "size": size,
    }
    if bad is not None:
        block["bad"] = list(bad)
    return block


def bullets(items: list[str], size: float = 9) -> Block:
    return {"t": "bullets", "items": [str(i) for i in items], "size": size}


def note(text: str, strong: str = "") -> Block:
    block: Block = {"t": "note", "text": text}
    if strong:
        block["strong"] = strong
    return block


def label(text: str, tone: str | None = None) -> Block:
    block: Block = {"t": "label", "text": text}
    if tone:
        block["tone"] = tone
    return block


def full(*blocks: Block) -> list[Block]:
    """``blocks`` as calculations: left out of a section printed at summary detail."""
    return [{**b, "full": True} for b in blocks]


def method(text: str) -> Block:
    """The small grey method statement under a table."""
    return p(text, size=8.5, muted=True)
