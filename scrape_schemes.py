import json
import time

from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs

from playwright.sync_api import sync_playwright


# =========================================================
# CONFIGURATION
# =========================================================

DATA_FOLDER = Path("data")

HTML_FOLDER = DATA_FOLDER / "scheme_html"

DATA_FOLDER.mkdir(parents=True, exist_ok=True)
HTML_FOLDER.mkdir(parents=True, exist_ok=True)

INPUT_FILE = DATA_FOLDER / "all_links.json"
OUTPUT_FILE = DATA_FOLDER / "raw_schemes.json"
FAILED_FILE = DATA_FOLDER / "failed_schemes.json"

MAX_RETRIES = 3
REQUEST_DELAY = 2


# =========================================================
# SAVE JSON SAFELY
# =========================================================

def save_json(file_path, data):

    temp_file = file_path.with_suffix(".tmp")

    with open(temp_file, "w", encoding="utf-8") as file:

        json.dump(
            data,
            file,
            indent=4,
            ensure_ascii=False
        )

    temp_file.replace(file_path)


# =========================================================
# LOAD PREVIOUSLY DOWNLOADED RECORDS
# =========================================================

def load_previous_results():

    # Check whether file exists

    if not OUTPUT_FILE.exists():

        print("No previous records found.")
        print("Starting fresh scraping.")

        return []

    # Check whether file is empty

    if OUTPUT_FILE.stat().st_size == 0:

        print("Empty JSON file detected.")
        print("Starting fresh scraping.")

        return []

    try:

        with open(
            OUTPUT_FILE,
            "r",
            encoding="utf-8-sig"
        ) as file:

            results = json.load(file)

        # Validate JSON structure

        if not isinstance(results, list):

            raise ValueError(
                "Expected a JSON list."
            )

        for record in results:

            if not isinstance(record, dict):

                raise ValueError(
                    "Invalid record format."
                )

            required_fields = [
                "scheme_id",
                "scheme_name",
                "source_url",
                "raw_content",
                "name_found"
            ]

            if not all(
                field in record
                for field in required_fields
            ):

                raise ValueError(
                    "Missing required fields."
                )

        print(
            f"Successfully loaded {len(results)} previous records."
        )

        return results

    except (json.JSONDecodeError, ValueError) as error:

        print("\nInvalid JSON detected.")
        print("Error:", error)

        # Create timestamped backup

        timestamp = datetime.now().strftime(
            "%Y%m%d_%H%M%S_%f"
        )

        backup_file = DATA_FOLDER / (
            f"raw_schemes_backup_{timestamp}.json"
        )

        OUTPUT_FILE.rename(backup_file)

        print("Backup created:", backup_file)
        print("Starting fresh scraping.")

        return []


# =========================================================
# URL VALIDATION - DATA INGESTION GUARDRAIL
# =========================================================

def is_scheme_url(url):

    try:

        parsed = urlparse(url)

        return (
            parsed.scheme == "https"
            and parsed.netloc == "www.tn.gov.in"
            and parsed.path == "/scheme_details.php"
            and bool(parse_qs(parsed.query).get("id"))
        )

    except ValueError:

        return False


# =========================================================
# LOAD AND FILTER SCHEME LINKS
# =========================================================

def load_scheme_links():

    if not INPUT_FILE.exists():

        raise FileNotFoundError(
            "all_links.json not found. "
            "Run extract_links.py first."
        )

    with open(
        INPUT_FILE,
        "r",
        encoding="utf-8-sig"
    ) as file:

        all_links = json.load(file)

    if not isinstance(all_links, list):

        raise ValueError(
            "all_links.json must contain a JSON list."
        )

    unique_schemes = {}

    for item in all_links:

        if not isinstance(item, dict):
            continue

        url = item.get("url", "").strip()

        name = item.get("name", "").strip()

        if is_scheme_url(url) and name:

            scheme_id = parse_qs(
                urlparse(url).query
            )["id"][0]

            unique_schemes[scheme_id] = {

                "scheme_id": scheme_id,

                "scheme_name": name,

                "source_url": url

            }

    return list(unique_schemes.values())


# =========================================================
# SCRAPE INDIVIDUAL SCHEME
# =========================================================

def scrape_scheme(page, scheme, index):

    url = scheme["source_url"]

    # Visit website

    response = page.goto(
        url,
        wait_until="domcontentloaded",
        timeout=60000
    )

    # Validate HTTP response

    if response is None:

        raise Exception(
            "No HTTP response received."
        )

    if response.status != 200:

        raise Exception(
            f"HTTP error: {response.status}"
        )

    # Validate final URL

    if not is_scheme_url(page.url):

        raise Exception(
            f"Unexpected redirect: {page.url}"
        )

    # Validate scheme ID

    final_id = parse_qs(
        urlparse(page.url).query
    )["id"][0]

    if final_id != scheme["scheme_id"]:

        raise Exception(
            "Scheme ID mismatch."
        )

    # Wait for page content

    page.locator("body").wait_for(
        state="visible",
        timeout=15000
    )

    page.wait_for_timeout(1500)

    # Extract website text

    raw_text = page.locator(
        "body"
    ).inner_text()

    # Remove unnecessary spaces and blank lines

    clean_lines = [

        " ".join(line.split())

        for line in raw_text.splitlines()

        if line.strip()

    ]

    raw_content = "\n".join(clean_lines)

    # Validate content

    if not raw_content:

        raise Exception(
            "Empty page content."
        )

    # Normalize scheme name

    normalized_name = " ".join(
        scheme["scheme_name"].lower().split()
    )

    normalized_content = " ".join(
        raw_content.lower().split()
    )

    # Check scheme name availability

    name_found = normalized_name in normalized_content

    # Extract complete HTML

    html_content = page.content()

    html_file = HTML_FOLDER / (
        f"scheme_{index:03d}.html"
    )

    html_file.write_text(
        html_content,
        encoding="utf-8"
    )

    # Create structured record

    result = {

        "scheme_id": scheme["scheme_id"],

        "scheme_name": scheme["scheme_name"],

        "source_url": scheme["source_url"],

        "page_title": page.title(),

        "raw_content": raw_content,

        "content_length": len(raw_content),

        "name_found": name_found,

        "validation_status": (
            "name_matched"
            if name_found
            else "needs_review"
        ),

        "html_file": str(html_file),

        "scraped_at": datetime.now(
            timezone.utc
        ).isoformat()

    }

    return result


# =========================================================
# DATA QUALITY EVALUATION
# =========================================================

def evaluate_scraping(schemes, results, failed_schemes):

    total = len(schemes)

    downloaded = len(results)

    failed = len(failed_schemes)

    matched = sum(
        1 for item in results
        if item.get("name_found", False)
    )

    needs_review = downloaded - matched

    empty_records = sum(
        1 for item in results
        if not item.get("raw_content", "").strip()
    )

    unique_ids = {

        item["scheme_id"]

        for item in results

    }

    duplicates = downloaded - len(unique_ids)

    success_rate = (
        downloaded / total * 100
        if total else 0
    )

    name_match_rate = (
        matched / downloaded * 100
        if downloaded else 0
    )

    evaluation = {

        "total_schemes": total,

        "downloaded": downloaded,

        "failed": failed,

        "name_matched": matched,

        "needs_review": needs_review,

        "empty_records": empty_records,

        "duplicate_records": duplicates,

        "success_rate": round(success_rate, 2),

        "name_match_rate": round(name_match_rate, 2)

    }

    save_json(
        DATA_FOLDER / "scraping_evaluation.json",
        evaluation
    )

    print("\n" + "=" * 65)
    print("SCRAPING SUMMARY AND DATA QUALITY EVALUATION")
    print("=" * 65)

    print(f"Total schemes       : {total}")
    print(f"Downloaded          : {downloaded}")
    print(f"Failed              : {failed}")
    print(f"Name matched        : {matched}")
    print(f"Needs review        : {needs_review}")
    print(f"Empty records       : {empty_records}")
    print(f"Duplicate records   : {duplicates}")
    print(f"Success rate        : {success_rate:.2f}%")
    print(f"Name match rate     : {name_match_rate:.2f}%")

    print("=" * 65)


# =========================================================
# MAIN FUNCTION
# =========================================================

def main():

    print("=" * 65)
    print("TAMIL NADU GOVERNMENT SCHEME SCRAPER")
    print("=" * 65)

    # Load scheme links

    try:

        schemes = load_scheme_links()

    except (FileNotFoundError, ValueError) as error:

        print("Input file error:", error)
        return

    print(
        f"\nTotal unique schemes: {len(schemes)}"
    )

    if not schemes:

        print("No valid scheme links found.")
        return

    # Load previous records safely

    results = load_previous_results()

    failed_schemes = []

    # Keep only current scheme IDs

    valid_ids = {

        scheme["scheme_id"]

        for scheme in schemes

    }

    results = list({

        item["scheme_id"]: item

        for item in results

        if item["scheme_id"] in valid_ids
        and item["raw_content"].strip()

    }.values())

    completed_ids = {

        item["scheme_id"]

        for item in results

    }

    print(
        f"Already downloaded: {len(completed_ids)}"
    )

    print(
        f"Remaining schemes: {len(schemes) - len(completed_ids)}"
    )

    # Start Playwright

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True
        )

        page = browser.new_page()

        try:

            for index, scheme in enumerate(
                schemes,
                start=1
            ):

                print("\n" + "-" * 65)

                print(
                    f"[{index}/{len(schemes)}] "
                    f"{scheme['scheme_name']}"
                )

                # Skip previously downloaded records

                if scheme["scheme_id"] in completed_ids:

                    print("Already downloaded. Skipping.")
                    continue

                # Retry mechanism

                for attempt in range(1, MAX_RETRIES + 1):

                    try:

                        result = scrape_scheme(
                            page,
                            scheme,
                            index
                        )

                    except Exception as error:

                        print(
                            f"Attempt {attempt} failed: {error}"
                        )

                        if attempt == MAX_RETRIES:

                            failed_schemes.append({

                                **scheme,

                                "error": str(error)

                            })

                            print("Status: Failed")

                        else:

                            time.sleep(3 * attempt)

                        continue

                    # Save successful record

                    results.append(result)

                    completed_ids.add(
                        scheme["scheme_id"]
                    )

                    # Save progress immediately

                    save_json(
                        OUTPUT_FILE,
                        results
                    )

                    print("Status: Downloaded")

                    print(
                        "Content length:",
                        result["content_length"]
                    )

                    print(
                        "Validation:",
                        result["validation_status"]
                    )

                    progress = (
                        len(results) / len(schemes)
                    ) * 100

                    print(
                        f"Progress: {progress:.2f}%"
                    )

                    break

                # Delay between requests

                time.sleep(REQUEST_DELAY)

        finally:

            browser.close()

    # Save final results

    save_json(
        OUTPUT_FILE,
        results
    )

    save_json(
        FAILED_FILE,
        failed_schemes
    )

    # Evaluate extracted data

    evaluate_scraping(
        schemes,
        results,
        failed_schemes
    )

    print("\nOUTPUT FILES")

    print("Raw data     :", OUTPUT_FILE)

    print("HTML files   :", HTML_FOLDER)

    print("Failed data  :", FAILED_FILE)

    print(
        "Evaluation   :",
        DATA_FOLDER / "scraping_evaluation.json"
    )

    # Display first scheme content

    if results:

        print("\n" + "=" * 65)

        print("FIRST SCHEME CONTENT")

        print("=" * 65)

        print(
            "\nScheme Name:",
            results[0]["scheme_name"]
        )

        print(
            "\nSource URL:",
            results[0]["source_url"]
        )

        print("\nRaw Content:\n")

        print(
            results[0]["raw_content"][:4000]
        )


# =========================================================
# RUN PROGRAM
# =========================================================

if __name__ == "__main__":

    main()