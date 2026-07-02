"""Parse savedrecs.ris and summarize."""
import re
from collections import Counter
from pathlib import Path

text = Path(r"C:\Users\A\Desktop\文献挖掘\savedrecs.ris").read_text(encoding="utf-8", errors="replace")
blocks = re.split(r"\nER\s*-\s*\n", text)
records = []
for b in blocks:
    if not b.strip():
        continue
    doi_m = re.search(r"^DO\s*-\s*(.+)$", b, re.M)
    ti_m = re.search(r"^TI\s*-\s*(.+)$", b, re.M)
    py_m = re.search(r"^PY\s*-\s*(\d+)$", b, re.M)
    m3_m = re.search(r"^M3\s*-\s*(.+)$", b, re.M)
    records.append({
        "doi": doi_m.group(1).strip() if doi_m else "",
        "title": ti_m.group(1).strip() if ti_m else "",
        "year": py_m.group(1) if py_m else "",
        "type": m3_m.group(1).strip() if m3_m else "",
    })

print(f"Total records: {len(records)}")
print(f"With DOI: {sum(1 for r in records if r['doi'])}")
print(f"Without DOI: {sum(1 for r in records if not r['doi'])}")
print("\nBy type (M3):")
for k, v in Counter(r["type"] or "unknown" for r in records).most_common():
    print(f"  {k}: {v}")
print("\nBy DOI prefix:")
prefixes = Counter()
for r in records:
    if r["doi"]:
        prefixes[r["doi"].split("/")[0]] += 1
for k, v in prefixes.most_common(15):
    print(f"  {k}: {v}")

no_doi = [r for r in records if not r["doi"]]
if no_doi:
    print(f"\nNo DOI samples ({len(no_doi)}):")
    for r in no_doi[:5]:
        print(f"  - {r['title'][:70]} ({r['type']})")
