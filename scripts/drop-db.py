#!/usr/bin/env python3
"""Delete all data from the InfluxDB bucket without touching the configuration.

Reads connection details from config/influxdb.json (or the path set by
INFLUXDB_CONFIG_PATH). Uses the InfluxDB delete API to purge all records
in the bucket for the full time range, then confirms the result.

Usage:
    python scripts/drop-db.py                          # inside Docker network
    python scripts/drop-db.py --url http://localhost:8086  # from host machine
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path


def load_config(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", help="Override the InfluxDB URL from the config file (e.g. http://localhost:8086)")
    args = parser.parse_args()

    config_path = os.getenv(
        "INFLUXDB_CONFIG_PATH",
        Path(__file__).parent.parent / "config" / "influxdb.json",
    )

    try:
        cfg = load_config(str(config_path))
    except FileNotFoundError:
        print(f"Error: config file not found at {config_path}", file=sys.stderr)
        sys.exit(1)

    url = args.url or cfg["url"]
    token = cfg.get("token", "")
    org = cfg["org"]
    bucket = cfg["bucket"]

    print(f"  URL   : {url}")
    print(f"  Org   : {org}")
    print(f"  Bucket: {bucket}")
    print()
    answer = input("This will permanently delete ALL data in the bucket. Type 'yes' to confirm: ")
    if answer.strip().lower() != "yes":
        print("Aborted.")
        sys.exit(0)

    try:
        from influxdb_client import InfluxDBClient
        from influxdb_client.client.delete_api import DeleteApi
    except ImportError:
        print("Error: influxdb-client is not installed. Run: pip install influxdb-client", file=sys.stderr)
        sys.exit(1)

    start = datetime(1970, 1, 1, tzinfo=timezone.utc)
    stop = datetime(2100, 1, 1, tzinfo=timezone.utc)

    print("Deleting...", end=" ", flush=True)
    with InfluxDBClient(url=url, token=token, org=org) as client:
        delete_api: DeleteApi = client.delete_api()
        delete_api.delete(start=start, stop=stop, predicate="", bucket=bucket, org=org)

    print("done.")
    print(f"All data in bucket '{bucket}' has been deleted.")


if __name__ == "__main__":
    main()
