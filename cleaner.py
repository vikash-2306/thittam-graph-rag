import json
import re

from pathlib import Path
from urllib.parse import urlparse, parse_qs


# =========================================================
# CONFIGURATION
# =========================================================

DATA_FOLDER = Path("data")

INPUT_FILE = DATA_FOLDER / "raw_schemes.json"

OUTPUT_FILE = DATA_FOLDER / "clean_schemes.json"

EVALUATION_FILE = DATA_FOLDER / "cleaning_evaluation.json"

REVIEW_FILE = DATA_FOLDER / "review_schemes.json"


# =========================================================
# FIELD MAPPING
# =========================================================

FIELD_MAPPING = {

    "concerned department": "department",

    "concerned district": "district",

    "organisation name": "organisation",

    "scheme title/name": "scheme_name",

    "associated scheme": "associated_scheme",

    "sponsered by": "sponsored_by",

    "sponsored by": "sponsored_by",

    "funding pattern": "funding_pattern",

    "beneficiaries": "beneficiaries",

    "types of benefits": "benefit_type",

    "eligibility criteria": "eligibility",

    "income": "income",

    "age from": "age_from",

    "age to": "age_to",

    "community": "community",

    "how to avail": "application_process",

    "validity of the scheme": "validity",

    "introduced on": "introduced_on",

    "description": "description",

    "scheme type": "scheme_type",

    "uploaded file": "uploaded_file"

}


# =========================================================
# SAVE JSON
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
# LOAD RAW DATA
# =========================================================

def load_raw_data():

    if not INPUT_FILE.exists():

        raise FileNotFoundError(
            "raw_schemes.json not found."
        )

    with open(
        INPUT_FILE,
        "r",
        encoding="utf-8-sig"
    ) as file:

        data = json.load(file)

    if not isinstance(data, list) or not data:

        raise ValueError(
            "Expected a non-empty JSON list."
        )

    return data


# =========================================================
# CLEAN INDIVIDUAL VALUES
# =========================================================

def clean_value(value):

    if value is None:
        return None

    value = str(value).strip()

    # Remove extra spaces

    value = re.sub(r"\s+", " ", value)

    # Handle missing values

    missing_values = {

        "",
        "-",
        "--",
        "na",
        "n/a",
        "null",
        "none",
        "nil"

    }

    if value.casefold() in missing_values:

        return None

    return value


# =========================================================
# EXTRACT STRUCTURED FIELDS
# =========================================================

def extract_fields(raw_content):

    fields = {

        field: None

        for field in FIELD_MAPPING.values()

    }

    lines = raw_content.splitlines()

    current_field = None

    started = False

    for line in lines:

        line = line.strip()

        if not line:
            continue

        lower_line = line.casefold()

        # Ignore website header

        if not started:

            if lower_line.startswith(
                "concerned department:"
            ):

                started = True

            else:

                continue

        # Stop before footer

        if lower_line.startswith((
            "content owned and maintained by",
            "site designed and developed by",
            "queries/comments",
            "disclaimer |"
        )):

            break

        # Ignore section headings

        if lower_line in {

            "scheme details:",
            "scheme details"

        }:

            current_field = None
            continue

        # Split only at the first colon

        key, separator, value = line.partition(":")

        normalized_key = key.strip().casefold()

        if separator and normalized_key in FIELD_MAPPING:

            current_field = FIELD_MAPPING[normalized_key]

            fields[current_field] = clean_value(value)

        elif current_field:

            # Handle multiline content

            previous_value = fields[current_field] or ""

            fields[current_field] = clean_value(
                previous_value + " " + line
            )

    return fields


# =========================================================
# SOURCE URL VALIDATION
# =========================================================

def validate_url(url, scheme_id):

    if not isinstance(url, str):

        return False

    try:

        parsed = urlparse(url)

        query = parse_qs(parsed.query)

        return (

            parsed.scheme == "https"

            and parsed.netloc == "www.tn.gov.in"

            and parsed.path == "/scheme_details.php"

            and query.get("id") == [scheme_id]

        )

    except ValueError:

        return False


# =========================================================
# DATA VALIDATION GUARDRAILS
# =========================================================

def validate_record(record, original_name):

    errors = []

    if not record.get("scheme_id"):

        errors.append("Missing scheme ID")

    if not record.get("scheme_name"):

        errors.append("Missing scheme name")

    if not record.get("department"):

        errors.append("Missing department")

    if not validate_url(
        record.get("source_url"),
        record.get("scheme_id")
    ):

        errors.append("Invalid source URL or ID mismatch")

    if (
        record.get("scheme_name")
        and original_name
        and record["scheme_name"].casefold()
        != original_name.casefold()
    ):

        errors.append("Scheme name mismatch")

    # Check whether meaningful content exists

    important_fields = [

        "description",
        "beneficiaries",
        "funding_pattern",
        "eligibility",
        "application_process"

    ]

    if not any(
        record.get(field)
        for field in important_fields
    ):

        errors.append("Insufficient scheme information")

    return errors


# =========================================================
# DATA QUALITY EVALUATION
# =========================================================

def evaluate_data(raw_data, clean_data, review_data):

    total = len(raw_data)

    valid = len(clean_data)

    review = len(review_data)

    validation_rate = (

        valid / total * 100

        if total else 0

    )

    fields_to_check = [

        "scheme_name",
        "department",
        "district",
        "organisation",
        "sponsored_by",
        "funding_pattern",
        "beneficiaries",
        "benefit_type",
        "eligibility",
        "income",
        "age_from",
        "age_to",
        "community",
        "application_process",
        "validity",
        "introduced_on",
        "description",
        "source_url"

    ]

    field_completeness = {}

    for field in fields_to_check:

        available = sum(

            1 for record in clean_data

            if record.get(field) is not None

        )

        missing = valid - available

        percentage = (

            available / valid * 100

            if valid else 0

        )

        field_completeness[field] = {

            "available": available,

            "missing": missing,

            "completeness": round(percentage, 2)

        }

    evaluation = {

        "total_records": total,

        "valid_records": valid,

        "review_records": review,

        "validation_rate": round(validation_rate, 2),

        "field_completeness": field_completeness

    }

    save_json(EVALUATION_FILE, evaluation)

    print("\n" + "=" * 70)

    print("DATA CLEANING EVALUATION")

    print("=" * 70)

    print(f"Total raw records    : {total}")

    print(f"Valid records        : {valid}")

    print(f"Needs review         : {review}")

    print(f"Validation rate      : {validation_rate:.2f}%")

    print("\nFIELD COMPLETENESS")

    print("-" * 70)

    print(
        f"{'Field':<25}"
        f"{'Available':<15}"
        f"{'Missing':<15}"
        f"{'Completeness'}"
    )

    print("-" * 70)

    for field, metrics in field_completeness.items():

        print(
            f"{field:<25}"
            f"{metrics['available']:<15}"
            f"{metrics['missing']:<15}"
            f"{metrics['completeness']:.2f}%"
        )

    print("=" * 70)


# =========================================================
# MAIN FUNCTION
# =========================================================

def main():

    print("=" * 70)

    print("TAMIL NADU SCHEME DATA CLEANER")

    print("=" * 70)

    raw_data = load_raw_data()

    print(f"\nRaw records loaded: {len(raw_data)}")

    clean_data = []

    review_data = []

    seen_ids = set()

    for index, item in enumerate(raw_data, start=1):

        if not isinstance(item, dict):

            review_data.append({

                "record": item,

                "errors": ["Invalid record structure"]

            })

            continue

        raw_content = item.get("raw_content")

        if not isinstance(raw_content, str):

            review_data.append({

                "record": item,

                "errors": ["Invalid raw content"]

            })

            continue

        # Extract fields

        fields = extract_fields(raw_content)

        # Create structured record

        record = {

            "scheme_id": clean_value(
                item.get("scheme_id")
            ),

            **fields,

            "source_url": item.get("source_url"),

            "scraped_at": item.get("scraped_at")

        }

        original_name = clean_value(
            item.get("scheme_name")
        )

        # Apply guardrails

        errors = validate_record(
            record,
            original_name
        )

        # Duplicate detection

        if record["scheme_id"] in seen_ids:

            errors.append("Duplicate scheme ID")

        print("\n" + "-" * 70)

        print(
            f"[{index}/{len(raw_data)}] "
            f"{original_name}"
        )

        if errors:

            print("Status: NEEDS REVIEW")

            print("Errors:", errors)

            review_data.append({

                "record": record,

                "errors": errors

            })

        else:

            seen_ids.add(record["scheme_id"])

            clean_data.append(record)

            print("Status: VALID")

    # Save cleaned records

    save_json(OUTPUT_FILE, clean_data)

    save_json(REVIEW_FILE, review_data)

    # Evaluate data quality

    evaluate_data(
        raw_data,
        clean_data,
        review_data
    )

    # Display sample record

    if clean_data:

        print("\nFIRST CLEANED SCHEME")

        print("=" * 70)

        print(

            json.dumps(

                clean_data[0],

                indent=4,

                ensure_ascii=False

            )

        )

    print("\nOUTPUT FILES")

    print("Cleaned data :", OUTPUT_FILE)

    print("Review data  :", REVIEW_FILE)

    print("Evaluation   :", EVALUATION_FILE)

    print("\nData cleaning completed.")


if __name__ == "__main__":

    main()