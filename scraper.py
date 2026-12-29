from playwright.sync_api import sync_playwright
from pathlib import Path
import json

# Create data directory
data_folder = Path("data")
data_folder.mkdir(exist_ok=True)

# Government websites
websites = {
    "original": "https://www.tn.gov.in/scheme_list.php?dep_id=Mg==",
    "agriculture": "https://www.tnagrisnet.tn.gov.in/home/schemes/en?dept=A"
}


def inspect_website(page, name, url):

    print("\n" + "=" * 60)
    print("Website:", name)
    print("=" * 60)

    response = page.goto(
        url,
        wait_until="domcontentloaded",
        timeout=60000
    )

    page.wait_for_timeout(5000)

    print("Status Code:", response.status if response else "Unknown")
    print("Final URL:", page.url)
    print("Page Title:", page.title())

    # Extract visible text
    text = page.locator("body").inner_text()

    # Save website text
    (data_folder / f"{name}.txt").write_text(
        text,
        encoding="utf-8"
    )

    # Save HTML
    (data_folder / f"{name}.html").write_text(
        page.content(),
        encoding="utf-8"
    )

    # Extract links
    links = page.locator("a[href]").evaluate_all(
        """elements => elements.map(element => ({
            text: element.innerText.trim(),
            url: element.href
        }))"""
    )

    # Extract dropdown information
    dropdowns = page.locator("select").evaluate_all(
        """elements => elements.map(element => ({
            id: element.id,
            name: element.name,
            options: Array.from(element.options).map(option => ({
                text: option.text.trim(),
                value: option.value
            }))
        }))"""
    )

    # Count tables
    tables = page.locator("table").count()

    # Store inspection results
    result = {
        "url": page.url,
        "title": page.title(),
        "total_links": len(links),
        "total_dropdowns": len(dropdowns),
        "total_tables": tables,
        "links": links,
        "dropdowns": dropdowns
    }

    with open(
        data_folder / f"{name}_inspection.json",
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(result, file, indent=4, ensure_ascii=False)

    # Save screenshot
    page.screenshot(
        path=str(data_folder / f"{name}.png"),
        full_page=True
    )

    print("\nTotal Links:", len(links))
    print("Total Dropdowns:", len(dropdowns))
    print("Total Tables:", tables)

    print("\nDROPDOWN DETAILS")

    for dropdown in dropdowns:
        print("\nID:", dropdown["id"])
        print("Name:", dropdown["name"])
        print("Options:", len(dropdown["options"]))

        for option in dropdown["options"][:10]:
            print(" -", option["text"])

    print("\nWEBSITE CONTENT PREVIEW")
    print(text[:1500])

    print("\nInspection completed successfully.")


def main():

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=False
        )

        for name, url in websites.items():

            page = browser.new_page()

            try:
                inspect_website(page, name, url)

            except Exception as error:
                print(f"\nError inspecting {name}: {error}")

            finally:
                page.close()

        browser.close()


if __name__ == "__main__":
    main()