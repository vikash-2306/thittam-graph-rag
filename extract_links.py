from bs4 import BeautifulSoup
from pathlib import Path
from urllib.parse import urljoin
import json

# Base URL
BASE_URL = "https://www.tn.gov.in/scheme_list.php?dep_id=Mg=="

# Read previously saved HTML
html_file = Path("data/original.html")

html_content = html_file.read_text(encoding="utf-8")

soup = BeautifulSoup(html_content, "html.parser")

# Extract all anchor tags
links = soup.find_all("a")

all_links = []

for link in links:

    name = link.get_text(" ", strip=True)
    href = link.get("href", "")
    onclick = link.get("onclick", "")

    if not name:
        continue

    full_url = urljoin(BASE_URL, href) if href else ""

    all_links.append({
        "name": name,
        "url": full_url,
        "onclick": onclick
    })

# Display extracted links
print("=" * 70)
print("EXTRACTED WEBSITE LINKS")
print("=" * 70)

for index, item in enumerate(all_links, start=1):

    print(f"\n{index}. {item['name']}")
    print("URL:", item["url"])

    if item["onclick"]:
        print("Onclick:", item["onclick"])

# Save links
with open(
    "data/all_links.json",
    "w",
    encoding="utf-8"
) as file:

    json.dump(
        all_links,
        file,
        indent=4,
        ensure_ascii=False
    )

print("\n" + "=" * 70)
print("Total named links:", len(all_links))
print("Saved to data/all_links.json")
print("=" * 70)

# Inspect scheme HTML structure
print("\nSCHEME HTML STRUCTURE\n")

target = soup.find(
    string=lambda text: text and "Training to Farmers" in text
)

if target:
    print(target.parent.prettify())

    print("\nPARENT CONTAINER\n")

    print(target.parent.parent.prettify()[:2000])
else:
    print("Scheme text not found.")