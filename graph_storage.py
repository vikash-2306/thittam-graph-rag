import os
import json

from pathlib import Path
from dotenv import load_dotenv
from neo4j import GraphDatabase


# =========================================================
# CONFIGURATION
# =========================================================

load_dotenv(override=True)

URI = os.getenv("NEO4J_URI")
USERNAME = os.getenv("NEO4J_USERNAME")
PASSWORD = os.getenv("NEO4J_PASSWORD")

GRAPH_FILE = Path("data/knowledge_graph.json")


# =========================================================
# ALLOWED NODE LABELS AND RELATIONSHIPS
# =========================================================

ALLOWED_LABELS = {
    "Scheme",
    "Department",
    "Sponsor",
    "Beneficiary",
    "Benefit",
    "Funding",
    "District",
    "Eligibility"
}

ALLOWED_RELATIONSHIPS = {
    "OFFERS",
    "SPONSORED_BY",
    "BENEFITS",
    "PROVIDES",
    "HAS_FUNDING",
    "AVAILABLE_IN",
    "ELIGIBLE_GROUP",
    "PREFERENCE_FOR",
    "HAS_ELIGIBILITY"
}


# =========================================================
# LOAD GRAPH DATA
# =========================================================

def load_graph():

    with open(
        GRAPH_FILE,
        "r",
        encoding="utf-8"
    ) as file:

        graph = json.load(file)

    return graph


# =========================================================
# VALIDATE GRAPH
# =========================================================

def validate_graph(graph):

    nodes = graph["nodes"]
    relationships = graph["relationships"]

    node_ids = set()

    for node in nodes:

        if node["label"] not in ALLOWED_LABELS:
            raise ValueError(
                f"Invalid node label: {node['label']}"
            )

        if not node["id"] or node["id"] in node_ids:
            raise ValueError("Missing or duplicate node ID")

        node_ids.add(node["id"])

    for relation in relationships:

        if relation["relationship"] not in ALLOWED_RELATIONSHIPS:
            raise ValueError("Invalid relationship type")

        if relation["source"] not in node_ids:
            raise ValueError("Source node missing")

        if relation["target"] not in node_ids:
            raise ValueError("Target node missing")

    print("Graph validation successful.")


# =========================================================
# CREATE NODES
# =========================================================

def create_nodes(tx, nodes):

    for label in sorted(ALLOWED_LABELS):

        records = [
            node for node in nodes
            if node["label"] == label
        ]

        if not records:
            continue

        query = f"""
        UNWIND $records AS row

        MERGE (n:TNSchemeKG {{id: row.id}})

        SET n:{label}

        SET n += row
        """

        tx.run(
            query,
            records=records
        ).consume()


# =========================================================
# CREATE RELATIONSHIPS
# =========================================================

def create_relationships(tx, relationships):

    for relation_type in sorted(ALLOWED_RELATIONSHIPS):

        records = [
            relation
            for relation in relationships
            if relation["relationship"] == relation_type
        ]

        if not records:
            continue

        query = f"""
        UNWIND $records AS row

        MATCH (a:TNSchemeKG {{id: row.source}})

        MATCH (b:TNSchemeKG {{id: row.target}})

        MERGE (a)-[r:{relation_type}]->(b)

        SET r.scheme_id = row.scheme_id,
            r.source_url = row.source_url

        RETURN count(r) AS processed
        """

        result = tx.run(
            query,
            records=records
        ).single()

        if result["processed"] != len(records):

            raise ValueError(
                f"Relationship mismatch: {relation_type}"
            )


# =========================================================
# IMPORT GRAPH
# =========================================================

def import_graph(tx, graph):

    create_nodes(
        tx,
        graph["nodes"]
    )

    create_relationships(
        tx,
        graph["relationships"]
    )


# =========================================================
# VERIFY DATABASE
# =========================================================

def verify_graph(session):

    node_query = """
    MATCH (n:TNSchemeKG)
    RETURN count(n) AS total_nodes
    """

    relationship_query = """
    MATCH (:TNSchemeKG)-[r]->(:TNSchemeKG)
    RETURN count(r) AS total_relationships
    """

    node_count = session.run(
        node_query
    ).single()["total_nodes"]

    relationship_count = session.run(
        relationship_query
    ).single()["total_relationships"]

    return node_count, relationship_count


# =========================================================
# MAIN FUNCTION
# =========================================================

def main():

    print("=" * 60)
    print("NEO4J KNOWLEDGE GRAPH STORAGE")
    print("=" * 60)

    if not all([URI, USERNAME, PASSWORD]):
        raise ValueError(
            "Neo4j credentials missing from .env"
        )

    graph = load_graph()

    print("\nJSON graph loaded successfully.")

    print("Total nodes:", len(graph["nodes"]))

    print(
        "Total relationships:",
        len(graph["relationships"])
    )

    validate_graph(graph)

    driver = GraphDatabase.driver(
        URI,
        auth=(USERNAME, PASSWORD)
    )

    try:

        driver.verify_connectivity()

        print("\nNeo4j connected successfully.")

        with driver.session() as session:

            # Prevent duplicate project node IDs

            session.run("""
                CREATE CONSTRAINT tn_scheme_kg_id
                IF NOT EXISTS
                FOR (n:TNSchemeKG)
                REQUIRE n.id IS UNIQUE
            """).consume()

            print("\nCreating nodes and relationships...")

            session.execute_write(
                import_graph,
                graph
            )

            print("Graph imported successfully.")

            nodes, relationships = verify_graph(session)

            print("\n" + "=" * 60)
            print("DATABASE VERIFICATION")
            print("=" * 60)

            print("Total nodes:", nodes)

            print(
                "Total relationships:",
                relationships
            )

            if (
                nodes == len(graph["nodes"])
                and relationships == len(graph["relationships"])
            ):

                print("\nVerification successful.")

            else:

                print("\nWarning: Graph count mismatch.")

    finally:

        driver.close()

        print("\nNeo4j connection closed.")


if __name__ == "__main__":

    main()