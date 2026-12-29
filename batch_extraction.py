import json
import time
import hashlib

from pathlib import Path
from collections import Counter

from groq import (
    RateLimitError,
    AuthenticationError,
    PermissionDeniedError,
    NotFoundError,
    BadRequestError
)

from entity_extraction import (
    load_data,
    extract_entities,
    validate_entities,
    create_graph,
    evaluate_extraction,
    MODEL_NAME
)


# =========================================================
# CONFIGURATION
# =========================================================

DATA_FOLDER = Path("data")

CHECKPOINT_FILE = DATA_FOLDER / "extraction_checkpoint.json"

GRAPH_FILE = DATA_FOLDER / "knowledge_graph.json"

FAILED_FILE = DATA_FOLDER / "failed_extractions.json"

EVALUATION_FILE = DATA_FOLDER / "batch_evaluation.json"

REVIEW_FILE = DATA_FOLDER / "extraction_review.json"

MAX_RETRIES = 3

REQUEST_DELAY = 5

EXTRACTION_VERSION = "1"


# =========================================================
# SAVE JSON SAFELY
# =========================================================

def save_json(file_path, data):

    temp_file = file_path.with_suffix(".tmp")

    with open(
        temp_file,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            data,
            file,
            indent=4,
            ensure_ascii=False
        )

    temp_file.replace(file_path)


# =========================================================
# GENERATE RECORD FINGERPRINT
# =========================================================

def get_fingerprint(scheme):

    content = json.dumps(
        {
            "scheme": scheme,
            "model": MODEL_NAME,
            "version": EXTRACTION_VERSION
        },
        sort_keys=True,
        ensure_ascii=False
    )

    return hashlib.sha256(
        content.encode("utf-8")
    ).hexdigest()


# =========================================================
# LOAD CHECKPOINT
# =========================================================

def load_checkpoint():

    if not CHECKPOINT_FILE.exists():

        return {}

    if CHECKPOINT_FILE.stat().st_size == 0:

        return {}

    try:

        with open(
            CHECKPOINT_FILE,
            "r",
            encoding="utf-8"
        ) as file:

            checkpoint = json.load(file)

        if not isinstance(checkpoint, dict):

            raise ValueError(
                "Invalid checkpoint structure"
            )

        return checkpoint

    except (ValueError, json.JSONDecodeError) as error:

        raise RuntimeError(
            "Checkpoint is invalid. "
            "Inspect extraction_checkpoint.json "
            "before continuing."
        ) from error


# =========================================================
# VALIDATE LLM RESPONSE STRUCTURE
# =========================================================

def validate_structure(data):

    required_fields = [

        "districts",

        "eligible_groups",

        "preferred_groups",

        "eligibility_conditions"

    ]

    if not isinstance(data, dict):

        raise ValueError(
            "Expected a JSON object."
        )

    for field in required_fields:

        if field not in data:

            raise ValueError(
                f"Missing field: {field}"
            )

        if not isinstance(data[field], list):

            raise ValueError(
                f"Invalid list: {field}"
            )

        if not all(
            isinstance(value, str)
            for value in data[field]
        ):

            raise ValueError(
                f"Invalid entity type: {field}"
            )


# =========================================================
# PROCESS INDIVIDUAL SCHEME
# =========================================================

def process_scheme(scheme):

    description = scheme.get("description") or ""

    # Extract entities using Groq

    extracted_data = extract_entities(scheme)

    # Validate JSON schema

    validate_structure(extracted_data)

    # Apply source-grounding guardrails

    entities, rejected = validate_entities(
        extracted_data,
        description
    )

    # Create graph

    graph = create_graph(
        scheme,
        entities
    )

    # Evaluate graph

    evaluation = evaluate_extraction(
        scheme,
        graph,
        entities,
        rejected
    )

    if evaluation["invalid_relationships"] > 0:

        raise ValueError(
            "Graph contains invalid relationships."
        )

    return {

        "scheme_id": scheme["scheme_id"],

        "scheme_name": scheme["scheme_name"],

        "source_url": scheme["source_url"],

        "fingerprint": get_fingerprint(scheme),

        "model": MODEL_NAME,

        "raw_entities": extracted_data,

        "validated_entities": entities,

        "rejected_entities": rejected,

        "graph": graph,

        "evaluation": evaluation

    }


# =========================================================
# GET RATE LIMIT WAIT TIME
# =========================================================

def get_wait_time(error, attempt):

    default_wait = 30 * attempt

    response = getattr(error, "response", None)

    if response is not None:

        retry_after = response.headers.get(
            "retry-after"
        )

        if retry_after:

            try:

                return max(
                    float(retry_after) + 2,
                    5
                )

            except ValueError:

                pass

    return default_wait


# =========================================================
# RETRY MECHANISM
# =========================================================

def process_with_retry(scheme):

    for attempt in range(1, MAX_RETRIES + 1):

        try:

            return process_scheme(scheme)

        except RateLimitError as error:

            wait_time = get_wait_time(
                error,
                attempt
            )

            print("\nGroq API rate limit reached.")

            if attempt == MAX_RETRIES or wait_time > 300:

                raise

            print(
                f"Waiting {wait_time:.1f} seconds..."
            )

            time.sleep(wait_time)

        except (
            AuthenticationError,
            PermissionDeniedError,
            NotFoundError,
            BadRequestError
        ):

            raise

        except Exception as error:

            print(
                f"Attempt {attempt} failed: "
                f"{type(error).__name__}"
            )

            if attempt == MAX_RETRIES:

                raise

            time.sleep(5 * attempt)


# =========================================================
# MERGE ALL KNOWLEDGE GRAPHS
# =========================================================

def merge_graphs(checkpoint):

    all_nodes = {}

    all_relationships = {}

    for result in checkpoint.values():

        graph = result["graph"]

        for node in graph["nodes"]:

            node_id = node["id"]

            if node_id not in all_nodes:

                all_nodes[node_id] = node

        for relation in graph["relationships"]:

            key = (

                relation["source"],

                relation["relationship"],

                relation["target"]

            )

            all_relationships[key] = relation

    final_graph = {

        "nodes": list(all_nodes.values()),

        "relationships": list(
            all_relationships.values()
        )

    }

    return final_graph


# =========================================================
# OVERALL EVALUATION
# =========================================================

def evaluate_batch(
    schemes,
    checkpoint,
    graph,
    failed
):

    total_schemes = len(schemes)

    completed = len(checkpoint)

    failed_count = len(failed)

    pending = total_schemes - completed - failed_count

    total_nodes = len(graph["nodes"])

    total_relationships = len(
        graph["relationships"]
    )

    accepted = sum(

        result["evaluation"]["accepted_entities"]

        for result in checkpoint.values()

    )

    rejected = sum(

        result["evaluation"]["rejected_entities"]

        for result in checkpoint.values()

    )

    total_entities = accepted + rejected

    source_match_rate = (

        round(
            accepted / total_entities * 100,
            2
        )

        if total_entities else None

    )

    completion_rate = (

        round(
            completed / total_schemes * 100,
            2
        )

        if total_schemes else 0

    )

    node_distribution = Counter(

        node["label"]

        for node in graph["nodes"]

    )

    relationship_distribution = Counter(

        relation["relationship"]

        for relation in graph["relationships"]

    )

    node_ids = {

        node["id"]

        for node in graph["nodes"]

    }

    invalid_relationships = sum(

        1 for relation in graph["relationships"]

        if relation["source"] not in node_ids

        or relation["target"] not in node_ids

    )

    empty_extractions = sum(

        1 for result in checkpoint.values()

        if result["evaluation"]["accepted_entities"] == 0

    )

    evaluation = {

        "model": MODEL_NAME,

        "total_schemes": total_schemes,

        "completed_schemes": completed,

        "failed_schemes": failed_count,

        "pending_schemes": pending,

        "completion_rate": completion_rate,

        "total_unique_nodes": total_nodes,

        "total_unique_relationships": total_relationships,

        "accepted_entities": accepted,

        "rejected_entities": rejected,

        "source_match_rate": source_match_rate,

        "empty_llm_extractions": empty_extractions,

        "invalid_relationships": invalid_relationships,

        "node_distribution": dict(node_distribution),

        "relationship_distribution": dict(
            relationship_distribution
        )

    }

    return evaluation


# =========================================================
# SAVE FINAL OUTPUT
# =========================================================

def save_outputs(schemes, checkpoint, failed):

    graph = merge_graphs(checkpoint)

    evaluation = evaluate_batch(

        schemes,

        checkpoint,

        graph,

        failed

    )

    review_records = []

    for result in checkpoint.values():

        if (
            result["rejected_entities"]

            or result["evaluation"]["accepted_entities"] == 0
        ):

            review_records.append({

                "scheme_id": result["scheme_id"],

                "scheme_name": result["scheme_name"],

                "source_url": result["source_url"],

                "rejected_entities": result[
                    "rejected_entities"
                ],

                "validated_entities": result[
                    "validated_entities"
                ]

            })

    save_json(GRAPH_FILE, graph)

    save_json(FAILED_FILE, failed)

    save_json(EVALUATION_FILE, evaluation)

    save_json(REVIEW_FILE, review_records)

    print("\n" + "=" * 70)

    print("BATCH EXTRACTION EVALUATION")

    print("=" * 70)

    print(

        json.dumps(

            evaluation,

            indent=4,

            ensure_ascii=False

        )

    )

    print("\nOUTPUT FILES")

    print("Knowledge graph :", GRAPH_FILE)

    print("Checkpoint      :", CHECKPOINT_FILE)

    print("Evaluation      :", EVALUATION_FILE)

    print("Failed records  :", FAILED_FILE)

    print("Review records  :", REVIEW_FILE)


# =========================================================
# MAIN FUNCTION
# =========================================================

def main():

    print("=" * 70)

    print("BATCH KNOWLEDGE GRAPH EXTRACTION")

    print("=" * 70)

    schemes = load_data()

    saved_checkpoint = load_checkpoint()

    # Reuse only records matching current data and model

    checkpoint = {}

    for scheme in schemes:

        scheme_id = scheme["scheme_id"]

        previous = saved_checkpoint.get(scheme_id)

        if (

            isinstance(previous, dict)

            and previous.get("fingerprint")
            == get_fingerprint(scheme)

        ):

            checkpoint[scheme_id] = previous

    failed = []

    print("\nModel:", MODEL_NAME)

    print("Total schemes:", len(schemes))

    print("Already processed:", len(checkpoint))

    print("Remaining:", len(schemes) - len(checkpoint))

    try:

        for index, scheme in enumerate(
            schemes,
            start=1
        ):

            scheme_id = scheme["scheme_id"]

            scheme_name = scheme["scheme_name"]

            print("\n" + "-" * 70)

            print(
                f"[{index}/{len(schemes)}] "
                f"{scheme_name}"
            )

            if scheme_id in checkpoint:

                print("Already processed. Skipping.")

                continue

            try:

                result = process_with_retry(scheme)

            except (
                RateLimitError,
                AuthenticationError,
                PermissionDeniedError,
                NotFoundError,
                BadRequestError
            ) as error:

                print(
                    "\nAPI processing stopped:",
                    type(error).__name__
                )

                print(
                    "Check API access, request settings "
                    "or available quota."
                )

                print("Previous progress is preserved.")

                break

            except Exception as error:

                print(
                    "Extraction failed:",
                    type(error).__name__
                )

                failed.append({

                    "scheme_id": scheme_id,

                    "scheme_name": scheme_name,

                    "error_type": type(error).__name__

                })

                save_json(FAILED_FILE, failed)

                continue

            # Save successful extraction immediately

            checkpoint[scheme_id] = result

            save_json(
                CHECKPOINT_FILE,
                checkpoint
            )

            evaluation = result["evaluation"]

            print("Status: SUCCESS")

            print(
                "Nodes:",
                evaluation["total_nodes"]
            )

            print(
                "Relationships:",
                evaluation["total_relationships"]
            )

            print(
                "Accepted entities:",
                evaluation["accepted_entities"]
            )

            print(
                "Rejected entities:",
                evaluation["rejected_entities"]
            )

            print(
                "Source match rate:",
                evaluation["source_match_rate"]
            )

            progress = (

                len(checkpoint) / len(schemes)

            ) * 100

            print(
                f"Progress: {progress:.2f}%"
            )

            if index < len(schemes):

                time.sleep(REQUEST_DELAY)

    except KeyboardInterrupt:

        print("\nExecution stopped by user.")

        print("Completed records have been saved.")

    # Generate graph and reports from completed records

    save_outputs(

        schemes,

        checkpoint,

        failed

    )

    if len(checkpoint) == len(schemes):

        print("\nAll schemes processed successfully.")

    else:

        print("\nExtraction is incomplete.")

        print("Run batch_extraction.py again to resume.")


# =========================================================
# RUN PROGRAM
# =========================================================

if __name__ == "__main__":

    main()