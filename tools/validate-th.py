#!/usr/bin/env python3
"""Validate a Serpantinum language JSON against its English source."""
import json
import re
import sys
from pathlib import Path

TOKEN = re.compile(r"\{[^{}]+\}")

def flatten(obj, prefix=""):
    out = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else key
            out.update(flatten(value, path))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            out.update(flatten(value, f"{prefix}[{index}]"))
    elif isinstance(obj, str):
        out[prefix] = obj
    return out

def main():
    if len(sys.argv) != 3:
        raise SystemExit(f"Usage: {sys.argv[0]} ENGLISH.json TH.json")
    en_path, th_path = map(Path, sys.argv[1:])
    en = json.loads(en_path.read_text(encoding="utf-8"))
    th = json.loads(th_path.read_text(encoding="utf-8"))
    source = flatten(en)
    translated = flatten(th)
    missing = sorted(set(source) - set(translated))
    extra = sorted(set(translated) - set(source))
    placeholder_errors = []
    unchanged = []
    for key, original in source.items():
        if key not in translated:
            continue
        target = translated[key]
        if sorted(TOKEN.findall(original)) != sorted(TOKEN.findall(target)):
            placeholder_errors.append(key)
        if original == target:
            unchanged.append(key)
    print(f"Source strings: {len(source)}")
    print(f"Translation strings: {len(translated)}")
    print(f"Untranslated or unchanged: {len(unchanged)}")
    print(f"Missing keys: {len(missing)}")
    print(f"Extra keys: {len(extra)}")
    print(f"Placeholder mismatches: {len(placeholder_errors)}")
    if missing:
        print("\\nMissing keys (first 30):")
        print("\\n".join(missing[:30]))
    if extra:
        print("\\nExtra keys (first 30):")
        print("\\n".join(extra[:30]))
    if placeholder_errors:
        print("\\nPlaceholder mismatches:")
        print("\\n".join(placeholder_errors))
    if missing or extra or placeholder_errors:
        raise SystemExit(1)
    print("\\nJSON structure and placeholders: OK")

if __name__ == "__main__":
    main()
