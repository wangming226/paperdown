import requests, time, re
from pathlib import Path

text = Path(r"c:\Users\A\Desktop\文献挖掘\download_moc_papers.py").read_text(encoding="utf-8")
dois = re.findall(r'\("(10\.[^"]+)"', text)

for doi in dois:
    r = requests.get(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
        params={"query": f"DOI:{doi}", "format": "json", "pageSize": 1},
        timeout=20,
    )
    hits = r.json().get("resultList", {}).get("result", [])
    if hits:
        h = hits[0]
        print(f"{doi}\t{h.get('pmcid','')}\tOA={h.get('isOpenAccess','')}\t{h.get('title','')[:50]}")
    else:
        print(f"{doi}\t-\t-")
    time.sleep(0.25)
