#!/usr/bin/env python3
"""Pack recipes/adapters/<id>/ into one Browser Recipes catalog file.

Usage: python3 recipes/pack.py > recipes/catalog.json

The output has the same {adapters, workflows} shape as the community catalog's
scripts/pack.mjs, so the extension's Installed library import accepts it.
"""
import json
import sys
from pathlib import Path

ADAPTERS = Path(__file__).resolve().parent / "adapters"


def read_definition(path, expected_id):
    definition = json.loads(path.read_text(encoding="utf-8"))
    if definition.get("id") != expected_id:
        raise SystemExit(f'Expected ID "{expected_id}" in {path.relative_to(ADAPTERS.parent)}')
    return definition


def pack_adapter(directory):
    adapter = read_definition(directory / "adapter.json", directory.name)
    if "recipes" in adapter:
        raise SystemExit(f"Place recipes for {directory.name} in its recipes/ directory")
    recipes = [read_definition(path, path.stem)
               for path in sorted((directory / "recipes").glob("*.json"))]
    return {**adapter, "recipes": recipes}


def catalog():
    adapters = [pack_adapter(d) for d in sorted(ADAPTERS.iterdir()) if d.is_dir()]
    return {"adapters": adapters, "workflows": []}


def render():
    return json.dumps(catalog(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    sys.stdout.write(render())
