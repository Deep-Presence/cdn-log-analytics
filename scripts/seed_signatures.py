"""Validate and display the bot signature registry.

Usage:
    python scripts/seed_signatures.py

Loads all YAML signature files and prints a summary.
"""

from __future__ import annotations

from pathlib import Path

import yaml

SIGNATURES_DIR = Path(__file__).resolve().parents[1] / "core" / "classification" / "signatures"


def main() -> None:
    print(f"Signatures directory: {SIGNATURES_DIR}")
    print()

    total_bots = 0
    for yaml_file in sorted(SIGNATURES_DIR.glob("*.yaml")):
        with open(yaml_file) as f:
            data = yaml.safe_load(f)

        bots = data.get("bots", [])
        version = data.get("version", "unknown")
        print(f"  {yaml_file.name} (v{version}): {len(bots)} signatures")
        for bot in bots:
            print(f"    - {bot['id']}: {bot['name']} ({bot['visitor_type']})")
        total_bots += len(bots)

    print(f"\nTotal: {total_bots} bot signatures loaded from {len(list(SIGNATURES_DIR.glob('*.yaml')))} files")


if __name__ == "__main__":
    main()
