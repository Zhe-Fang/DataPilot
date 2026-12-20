"""Explicit workspace definitions. Only compatible, named rules enter a single-table loop."""

import json
import re
from collections.abc import Sequence
from hashlib import sha256
from sqlite3 import Row
from typing import Annotated
from unicodedata import normalize

from pydantic import Field, StringConstraints

from agent_app.schemas.common import Contract, IdStr, Sha256Str
from agent_app.schemas.profile import ProfileOut
from agent_app.storage.intake import default_dataset_id


class RuleText(Contract):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)]
    definition: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class BoundRule(RuleText):
    dataset_id: IdStr
    version: Annotated[int, Field(gt=0)]
    sha256: Sha256Str


def rule_scope(row: Row, profile: ProfileOut) -> str:
    """An automatic upload ID changes with the contents. Keep explicit IDs as scope."""
    auto_id = default_dataset_id(row["sha256"], row["sheet"])
    identity = [
        row["original_name"], None if row["dataset_id"] == auto_id else row["dataset_id"],
        row["sheet"], row["parser_profile_id"], row["header_row"] or 1,
        json.loads(row["text_columns_json"] or "[]"), row["published_at_column"],
        [(column.id, column.label, column.kind) for column in profile.columns],
    ]
    return sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def rule_key(text: str) -> str:
    return normalize("NFKC", text).strip().casefold()


def matching_rules(question: str, rules: Sequence[Row]) -> list[dict[str, str]]:
    """Prefer the longest name at each position. No fuzzy matches or broad fallback."""
    if not rules:
        return []
    question = rule_key(question)
    by_key = {row["name_key"]: row for row in rules}
    names = "|".join(re.escape(key) for key in sorted(by_key, key=len, reverse=True))
    found = []
    for match in re.finditer(names, question):
        key = match.group()
        # Avoid matching an abbreviation inside another identifier, e.g. AR in CARD.
        if key.isascii() and (
            (match.start() and re.match(r"[a-z0-9_]", question[match.start() - 1]))
            or re.match(r"[a-z0-9_]", question[match.end():])
        ):
            continue
        row = by_key[key]
        item = {"name": row["name"], "definition": row["definition"]}
        if item not in found:
            found.append(item)
        if len(found) == 4:
            break
    return found
