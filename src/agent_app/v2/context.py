"""Bound the history sent to the V2 planner without rewriting stored evidence."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from agent_app.budget import estimate_tokens_upper_bound

if TYPE_CHECKING:
    from agent_app.interactive.schemas import TurnMemory


# Soft targets for two variable sections, not the provider's context limit.
# The budget guard uses the same conservative UTF-8 estimate on the whole request.
TURN_TARGET = 2048
OBSERVATION_TARGET = 4096


def _encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _size(text: str) -> int:
    return estimate_tokens_upper_bound(text, protocol_overhead=0)


def recent_messages(turns: Sequence[TurnMemory]) -> list[dict[str, str]]:
    """Keep a contiguous suffix of scoped Q&A pairs, always including the latest."""
    remaining = TURN_TARGET
    messages = []
    for turn in reversed(turns):
        pair = [
            {"role": "user", "content": turn.question},
            {"role": "assistant", "content": turn.summary or turn.status},
        ]
        cost = _size(_encode(pair))
        if messages and cost > remaining:
            break
        messages[:0] = pair
        remaining -= cost
    return messages


def _compact(obs: dict[str, Any]) -> dict[str, Any]:
    compact = obs.copy()
    measure = obs.get("measure")
    if measure and measure.get("description") == obs["title"]:
        del compact["title"]

    table = obs.get("table")
    if table:
        columns, rows = table["columns"], table["rows"]
        keys = set(columns)
        # Sparse rows must not turn missing keys into nulls or discard extra cells.
        if columns and len(keys) == len(columns) and all(row.keys() == keys for row in rows):
            packed = table.copy()
            del packed["rows"]
            packed["rows_in_column_order"] = [[row[c] for c in columns] for row in rows]
            compact["table"] = packed
    return compact


def encode_observations(observations: Sequence[dict[str, Any]]) -> list[str]:
    """Change only the wire representation, never the call count or order."""
    encoded = [_encode(obs) for obs in observations]
    remaining = sum(_size(text) for text in encoded)
    for i, obs in enumerate(observations):
        if remaining <= OBSERVATION_TARGET or obs["decision"] == observations[-1]["decision"]:
            break
        if obs["status"] != "completed":
            continue
        candidate = _encode(_compact(obs))
        saved = _size(encoded[i]) - _size(candidate)
        if saved > 0:
            encoded[i] = candidate
            remaining -= saved
    return encoded
