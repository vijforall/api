#!/usr/bin/env python3
"""Run a SOQL SELECT against Salesforce (OAuth client credentials) and save to CSV.

Requires: pip install requests

Environment variables:
    SF_DOMAIN         My Domain URL, e.g. https://mycompany.my.salesforce.com
    SF_CLIENT_ID      Consumer Key
    SF_CLIENT_SECRET  Consumer Secret

Usage:
    python sf_query_to_csv.py "SELECT Id, Name, Owner.Name FROM Account LIMIT 100" -o accounts.csv
"""
import argparse
import csv
import os
import sys

import requests

API_VERSION = "v62.0"  # change if your org needs a different version
TIMEOUT = 60


def get_token(session, domain, client_id, client_secret):
    resp = session.post(
        f"{domain}/services/oauth2/token",
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        },
        timeout=TIMEOUT,
    )
    if not resp.ok:
        raise RuntimeError(f"Authentication failed ({resp.status_code}): {resp.text}")
    body = resp.json()
    return body["access_token"], body["instance_url"]


def run_query(session, instance_url, soql):
    """Yield records, following pagination."""
    url = f"{instance_url}/services/data/{API_VERSION}/query"
    params = {"q": soql}
    while url:
        resp = session.get(url, params=params, timeout=TIMEOUT)
        if not resp.ok:
            raise RuntimeError(f"Query failed ({resp.status_code}): {resp.text}")
        body = resp.json()
        yield from body["records"]
        next_path = body.get("nextRecordsUrl")
        url = f"{instance_url}{next_path}" if next_path else None
        params = None  # nextRecordsUrl already identifies the query


def flatten(record, prefix=""):
    """Turn parent relationships into columns such as Owner.Name."""
    row = {}
    for key, value in record.items():
        if key == "attributes":
            continue
        name = f"{prefix}{key}"
        if isinstance(value, dict) and "records" not in value:
            row.update(flatten(value, f"{name}."))
        elif isinstance(value, dict):
            raise ValueError(f"Child subquery '{name}' is not supported")
        else:
            row[name] = value
    return row


def write_csv(rows, path):
    if not rows:
        open(path, "w").close()
        return
    # Collect columns from all rows: a null parent lacks its dotted columns
    columns = list(dict.fromkeys(k for row in rows for k in row))
    # Drop the empty "Owner" column left by rows where the parent is null
    columns = [c for c in columns if not any(o.startswith(f"{c}.") for o in columns)]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description="Export a SOQL query to CSV")
    parser.add_argument("query", help="SOQL SELECT statement")
    parser.add_argument("-o", "--output", default="output.csv")
    args = parser.parse_args()

    words = args.query.split()
    if not words or words[0].upper() != "SELECT":
        sys.exit("Only SELECT queries are allowed.")

    missing = [v for v in ("SF_DOMAIN", "SF_CLIENT_ID", "SF_CLIENT_SECRET")
               if not os.getenv(v)]
    if missing:
        sys.exit(f"Missing environment variables: {', '.join(missing)}")

    try:
        with requests.Session() as session:
            token, instance_url = get_token(
                session,
                os.environ["SF_DOMAIN"].rstrip("/"),
                os.environ["SF_CLIENT_ID"],
                os.environ["SF_CLIENT_SECRET"],
            )
            session.headers["Authorization"] = f"Bearer {token}"
            rows = [flatten(r) for r in run_query(session, instance_url, args.query)]
        write_csv(rows, args.output)
    except (requests.RequestException, RuntimeError, ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")

    print(f"Wrote {len(rows)} records to {args.output}")


if __name__ == "__main__":
    main()
