"""Import of the official skill graph (``skills.json``)."""

import json
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.db import transaction

SKILLS_FILE = Path(settings.BASE_DIR) / "skills.json"


class TaxonomyError(ValueError):
    pass


@dataclass(frozen=True)
class TaxonomyEntry:
    id: int
    name: str
    parent_id: int | None


def parse_taxonomy(raw: list[dict]) -> list[TaxonomyEntry]:
    """Validate ids, names, parent references and category cycles."""
    entries: dict[int, TaxonomyEntry] = {}
    for item in raw:
        try:
            entry = TaxonomyEntry(
                id=int(item["id"]),
                name=str(item["name"]).strip(),
                parent_id=None if item.get("parent_id") is None else int(item["parent_id"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise TaxonomyError(f"Malformed entry: {item!r}") from exc
        if not entry.name:
            raise TaxonomyError(f"Skill {entry.id} has an empty name")
        if entry.id in entries:
            raise TaxonomyError(f"Duplicate skill id {entry.id}")
        entries[entry.id] = entry

    for entry in entries.values():
        if entry.parent_id is not None and entry.parent_id not in entries:
            raise TaxonomyError(f"Skill {entry.id} references unknown parent {entry.parent_id}")

    for entry in entries.values():
        seen = {entry.id}
        parent = entry.parent_id
        while parent is not None:
            if parent in seen:
                raise TaxonomyError(f"Category cycle involving skill {entry.id}")
            seen.add(parent)
            parent = entries[parent].parent_id
    return list(entries.values())


@transaction.atomic
def import_taxonomy(skill_model, raw: list[dict]) -> int:
    """Create or update official skills, preserving their original ids.

    Takes the model class so data migrations can pass the historical model.
    """
    entries = parse_taxonomy(raw)
    by_id = {}
    for entry in entries:
        skill, _ = skill_model.objects.update_or_create(
            official_id=entry.id,
            defaults={
                "key": str(entry.id),
                "name": entry.name,
                "kind": "official",
                "origin": "taxonomy",
            },
        )
        by_id[entry.id] = skill
    for entry in entries:
        skill = by_id[entry.id]
        skill.parent = by_id.get(entry.parent_id)
        skill.save(update_fields=["parent"])
    return len(entries)


def load_official_skills(skill_model=None, path: Path = SKILLS_FILE) -> int:
    if skill_model is None:
        from catalog.models import Skill as skill_model
    return import_taxonomy(skill_model, json.loads(path.read_text()))
