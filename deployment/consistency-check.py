#!/usr/bin/env python3
"""
Qdrant/Neo4j Consistency Check

Compares Qdrant point IDs with Neo4j node IDs to find orphaned records.
Outputs JSON report with counts and details.
"""

import json
import os
import sys
from datetime import datetime
from typing import Any

try:
    from qdrant_client import QdrantClient
    from neo4j import GraphDatabase
except ImportError as e:
    print(json.dumps({
        "error": f"Missing dependency: {e}",
        "install": "pip install qdrant-client neo4j"
    }))
    sys.exit(1)


def get_qdrant_ids(client: QdrantClient, collection: str) -> set[str]:
    """Get all point IDs from a Qdrant collection."""
    ids = set()
    offset = None
    limit = 100

    while True:
        result = client.scroll(
            collection_name=collection,
            limit=limit,
            offset=offset,
            with_payload=False,
            with_vectors=False
        )
        points, next_offset = result

        for point in points:
            ids.add(str(point.id))

        if next_offset is None or len(points) < limit:
            break
        offset = next_offset

    return ids


def get_neo4j_ids(driver, label: str = None) -> set[str]:
    """Get all node IDs from Neo4j."""
    ids = set()

    if label:
        query = f"MATCH (n:{label}) RETURN n.id AS id"
    else:
        query = "MATCH (n) WHERE n.id IS NOT NULL RETURN n.id AS id"

    with driver.session() as session:
        result = session.run(query)
        for record in result:
            if record["id"]:
                ids.add(str(record["id"]))

    return ids


def run_consistency_check() -> dict[str, Any]:
    """Run consistency check between Qdrant and Neo4j."""
    # Configuration from environment
    qdrant_host = os.environ.get("QDRANT_HOST", "localhost")
    qdrant_port = int(os.environ.get("QDRANT_PORT", "6333"))
    qdrant_collection = os.environ.get("QDRANT_COLLECTION", "engineer_team")

    neo4j_uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    neo4j_user = os.environ.get("NEO4J_USERNAME", "neo4j")
    neo4j_pass = os.environ.get("NEO4J_PASSWORD", "")
    neo4j_label = os.environ.get("NEO4J_LABEL", None)

    report = {
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "config": {
            "qdrant_host": qdrant_host,
            "qdrant_port": qdrant_port,
            "qdrant_collection": qdrant_collection,
            "neo4j_uri": neo4j_uri,
            "neo4j_label": neo4j_label
        },
        "counts": {},
        "orphaned_in_qdrant": [],
        "orphaned_in_neo4j": [],
        "status": "unknown",
        "errors": []
    }

    qdrant_ids = set()
    neo4j_ids = set()

    # Connect to Qdrant
    try:
        qdrant = QdrantClient(host=qdrant_host, port=qdrant_port)
        collections = [c.name for c in qdrant.get_collections().collections]

        if qdrant_collection not in collections:
            report["errors"].append(f"Qdrant collection '{qdrant_collection}' not found")
        else:
            qdrant_ids = get_qdrant_ids(qdrant, qdrant_collection)
    except Exception as e:
        report["errors"].append(f"Qdrant error: {str(e)}")

    # Connect to Neo4j
    try:
        driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_pass))
        driver.verify_connectivity()
        neo4j_ids = get_neo4j_ids(driver, neo4j_label)
        driver.close()
    except Exception as e:
        report["errors"].append(f"Neo4j error: {str(e)}")

    # Calculate orphans
    orphaned_in_qdrant = qdrant_ids - neo4j_ids
    orphaned_in_neo4j = neo4j_ids - qdrant_ids
    consistent_ids = qdrant_ids & neo4j_ids

    report["counts"] = {
        "qdrant_total": len(qdrant_ids),
        "neo4j_total": len(neo4j_ids),
        "consistent": len(consistent_ids),
        "orphaned_in_qdrant": len(orphaned_in_qdrant),
        "orphaned_in_neo4j": len(orphaned_in_neo4j)
    }

    # Limit orphan lists to first 100 for readability
    report["orphaned_in_qdrant"] = sorted(list(orphaned_in_qdrant))[:100]
    report["orphaned_in_neo4j"] = sorted(list(orphaned_in_neo4j))[:100]

    # Determine status
    if report["errors"]:
        report["status"] = "error"
    elif len(orphaned_in_qdrant) == 0 and len(orphaned_in_neo4j) == 0:
        report["status"] = "consistent"
    else:
        report["status"] = "inconsistent"

    return report


def main():
    """Main entry point."""
    report = run_consistency_check()
    print(json.dumps(report, indent=2))

    # Exit code based on status
    if report["status"] == "error":
        sys.exit(2)
    elif report["status"] == "inconsistent":
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
