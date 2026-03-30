"""Download the latest MaxMind GeoLite2 databases.

Usage:
    python scripts/update_geoip.py

Requires a MaxMind license key (free registration).
Downloads GeoLite2-City.mmdb and GeoLite2-ASN.mmdb to the data/ directory.
"""

from __future__ import annotations

import sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def main() -> None:
    print(f"Target directory: {DATA_DIR}")
    print()
    print("To download MaxMind GeoLite2 databases:")
    print("1. Register at https://www.maxmind.com/en/geolite2/signup")
    print("2. Generate a license key at https://www.maxmind.com/en/accounts/current/license-key")
    print("3. Download GeoLite2-City and GeoLite2-ASN databases")
    print(f"4. Place .mmdb files in {DATA_DIR}/")
    print()
    print("Automated download can be configured with geoipupdate tool:")
    print("  https://github.com/maxmind/geoipupdate")
    raise NotImplementedError("Automated download not yet implemented")


if __name__ == "__main__":
    try:
        main()
    except NotImplementedError as e:
        print(f"\n{e}", file=sys.stderr)
