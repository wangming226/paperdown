"""Check if Wiley papers have SI links on article pages."""
import http.cookiejar
import re
from pathlib import Path

import cloudscraper

COOKIE = Path(r"C:\Users\A\Downloads\onlinelibrary.wiley.com_cookies.txt")
DOIS = [
    ("10.1002/anie.202317808", "18_Angew - minireview"),
    ("10.1002/cctc.202401487", "17_ChemCatChem - review"),
    ("10.1002/cplu.202000408", "04_ChemPlusChem - perspective"),
    ("10.1002/anie.202407626", "31_Angew - minireview"),
]

jar = http.cookiejar.MozillaCookieJar(str(COOKIE))
jar.load(ignore_discard=True, ignore_expires=True)
sc = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})
sc.cookies = jar

for doi, label in DOIS:
    url = f"https://onlinelibrary.wiley.com/doi/full/{doi}"
    r = sc.get(url, timeout=90)
    html = r.text.lower()
    has_suppl = "supporting information" in html or "supplementary" in html
    links = re.findall(r'href="([^"]*(?:suppl|downloadSupplement)[^"]*)"', r.text, re.I)
    print(f"\n{label}")
    print(f"  status={r.status_code}  mentions_suppl={has_suppl}  links={len(links)}")
    for lk in links[:5]:
        print(f"    {lk[:100]}")
