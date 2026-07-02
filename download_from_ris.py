#!/usr/bin/env python3
"""Batch download PDF + SI from savedrecs.ris"""

import csv
import http.cookiejar
import json
import re
import time
from pathlib import Path
from urllib.parse import quote

import cloudscraper
import requests as plain_requests

try:
    from curl_cffi import requests as curl_requests

    HAS_CURL = True
except ImportError:
    HAS_CURL = False

BASE_DIR = Path(__file__).resolve().parent
RIS_FILE = BASE_DIR / "savedrecs.ris"
OUT_DIR = BASE_DIR / "RIS文献下载"
EMAIL = "moc.literature@proton.me"
COOKIE_WILEY = BASE_DIR / "onlinelibrary.wiley.com_cookies.txt"
COOKIE_ACS = BASE_DIR / "pubs.acs.org_cookies.txt"
COOKIE_ELSEVIER = BASE_DIR / "www.sciencedirect.com_cookies.txt"
# fallback Downloads folder
if not COOKIE_WILEY.exists():
    COOKIE_WILEY = Path(r"C:\Users\A\Downloads\onlinelibrary.wiley.com_cookies.txt")

LOG_CSV = OUT_DIR / "_download_log.csv"
FAILED_CSV = OUT_DIR / "_failed.csv"


def parse_ris(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"\nER\s*-\s*\n", text)
    records = []
    for i, b in enumerate(blocks, 1):
        if not b.strip():
            continue

        def field(tag):
            m = re.search(rf"^{tag}\s*-\s*(.+)$", b, re.M)
            return m.group(1).strip() if m else ""

        doi = field("DO")
        title = field("TI")
        records.append(
            {
                "id": i,
                "doi": doi.lower() if doi else "",
                "title": title,
                "year": field("PY"),
                "type": field("M3"),
                "journal": field("T2"),
            }
        )
    return records


def safe_folder_name(rec: dict) -> str:
    doi = rec["doi"]
    slug = doi.replace("/", "_").replace(".", "_") if doi else f"nodoi_{rec['id']:04d}"
    return f"{rec['id']:04d}_{slug}"[:120]


def is_pdf(data: bytes) -> bool:
    return len(data) > 3000 and (data[:4] == b"%PDF" or b"%PDF" in data[:4096])


def load_cookies(path: Path, scraper):
    if not path.exists():
        return False
    jar = http.cookiejar.MozillaCookieJar(str(path))
    jar.load(ignore_discard=True, ignore_expires=True)
    scraper.cookies.update(jar)
    return True


def make_scraper():
    return cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True}
    )


def fetch_elsevier(url: str, referer: str | None) -> bytes | None:
    if not COOKIE_ELSEVIER.exists() or not HAS_CURL:
        return None
    jar = http.cookiejar.MozillaCookieJar(str(COOKIE_ELSEVIER))
    jar.load(ignore_discard=True, ignore_expires=True)
    cookies = {c.name: c.value for c in jar}
    headers = {"Referer": referer} if referer else {}
    try:
        r = curl_requests.get(
            url, cookies=cookies, impersonate="chrome131", timeout=120, headers=headers
        )
        if r.status_code == 200 and is_pdf(r.content):
            return r.content
    except Exception:
        pass
    return None


def fetch(scraper, url, referer=None, timeout=120, doi="") -> bytes | None:
    if doi.startswith("10.1016/"):
        data = fetch_elsevier(url, referer)
        if data:
            return data
    headers = {}
    if referer:
        headers["Referer"] = referer
    try:
        r = scraper.get(url, timeout=timeout, allow_redirects=True, headers=headers)
        if r.status_code == 200 and (is_pdf(r.content) or r.content[:2] == b"PK"):
            return r.content
    except Exception:
        pass
    return None


def unpaywall_urls(doi: str, scraper) -> list[str]:
    urls = []
    try:
        r = scraper.get(
            f"https://api.unpaywall.org/v2/{quote(doi)}?email={EMAIL}", timeout=25
        )
        if r.status_code != 200:
            return urls
        j = r.json()
        for loc in [j.get("best_oa_location")] + j.get("oa_locations", []):
            if not loc:
                continue
            for k in ("url_for_pdf", "url"):
                u = loc.get(k)
                if u and u not in urls:
                    urls.append(u)
    except Exception:
        pass
    return urls


def rsc_pdf_urls(doi: str) -> list[str]:
    code = doi.split("/")[-1].lower()
    journal = code[1:3] if len(code) >= 3 else "cc"
    urls = []
    for year in range(2026, 2014, -1):
        urls.append(f"https://pubs.rsc.org/en/content/articlepdf/{year}/{journal}/{code}")
    return urls


def elsevier_pii(doi: str) -> str | None:
    try:
        r = plain_requests.get(f"https://doi.org/{doi}", allow_redirects=True, timeout=25)
        m = re.search(r"pii/([^/?]+)", r.url)
        if m:
            return m.group(1)
        r2 = plain_requests.get(f"https://api.crossref.org/works/{doi}", timeout=20)
        for link in r2.json()["message"].get("link", []):
            m = re.search(r"pii/([^/?]+)", link.get("URL", ""))
            if m:
                return m.group(1)
    except Exception:
        pass
    return None


def publisher_urls(doi: str) -> list[str]:
    urls = []
    if doi.startswith("10.1002/"):
        urls += [
            f"https://onlinelibrary.wiley.com/doi/pdfdirect/{doi}",
            f"https://onlinelibrary.wiley.com/doi/pdf/{doi}",
        ]
    elif doi.startswith("10.1021/"):
        urls += [
            f"https://pubs.acs.org/doi/pdf/{doi}",
            f"https://pubs.acs.org/doi/pdfdirect/{doi}?ref=article_openPDF",
        ]
    elif doi.startswith("10.1016/"):
        pii = elsevier_pii(doi)
        if pii:
            urls += [
                f"https://www.sciencedirect.com/science/article/pii/{pii}/pdfft?isDTMRedir=true&download=true",
                f"https://www.sciencedirect.com/science/article/pii/{pii}/pdfft",
            ]
    elif doi.startswith("10.1038/"):
        aid = doi.split("/")[-1]
        urls.append(f"https://www.nature.com/articles/{aid}.pdf")
    elif doi.startswith("10.3390/"):
        m = re.match(r"10\.3390/([a-z]+)(\d+)(\d+)", doi, re.I)
        if m:
            j, vol, art = m.group(1), str(int(m.group(2))), str(int(m.group(3)))
            issn = {"molecules": "1420-3049", "chemistry": "2624-8549"}.get(j.lower(), j)
            urls.append(f"https://www.mdpi.com/{issn}/{vol}/3/{art}/pdf")
    elif doi.startswith("10.1039/"):
        urls.extend(rsc_pdf_urls(doi))
    return urls


def referer_for(url: str) -> str | None:
    if "wiley.com" in url:
        return "https://onlinelibrary.wiley.com/"
    if "acs.org" in url:
        return "https://pubs.acs.org/"
    if "sciencedirect" in url or "elsevier" in url:
        return "https://www.sciencedirect.com/"
    return None


def pick_scraper(doi: str, wiley_sc, acs_sc, elsevier_sc, default_sc):
    if doi.startswith("10.1002/") and COOKIE_WILEY.exists():
        return wiley_sc
    if doi.startswith("10.1021/") and COOKIE_ACS.exists():
        return acs_sc
    if doi.startswith("10.1016/") and COOKIE_ELSEVIER.exists():
        return elsevier_sc
    return default_sc


def try_download_pdf(rec: dict, wiley_sc, acs_sc, elsevier_sc, default_sc) -> tuple[bool, str, bytes | None]:
    doi = rec["doi"]
    if not doi:
        return False, "", None

    scraper = pick_scraper(doi, wiley_sc, acs_sc, elsevier_sc, default_sc)
    tried = []

    for url in publisher_urls(doi) + unpaywall_urls(doi, default_sc):
        if url in tried:
            continue
        tried.append(url)
        ref = referer_for(url)
        data = fetch(scraper, url, referer=ref, doi=doi)
        if data and is_pdf(data):
            return True, url, data

    return False, "", None


def try_download_si(rec: dict, folder: Path, wiley_sc, acs_sc, elsevier_sc, default_sc) -> int:
    doi = rec["doi"]
    if not doi:
        return 0
    scraper = pick_scraper(doi, wiley_sc, acs_sc, elsevier_sc, default_sc)
    count = 0
    page_urls = []

    if doi.startswith("10.1002/"):
        page_urls.append(f"https://onlinelibrary.wiley.com/doi/full/{doi}")
    elif doi.startswith("10.1021/"):
        page_urls.append(f"https://pubs.acs.org/doi/full/{doi}")
    elif doi.startswith("10.1016/"):
        page_urls.append(f"https://doi.org/{doi}")
    elif doi.startswith("10.1039/"):
        code = doi.split("/")[-1].lower()
        page_urls.append(f"https://pubs.rsc.org/en/content/articlehtml/2024/cc/{code}")

    for page in page_urls:
        try:
            r = scraper.get(page, timeout=60, headers={"Referer": referer_for(page) or page})
            links = set(
                re.findall(
                    r'href="([^"]*(?:suppl|supplement|downloadSupplement|esi)[^"]*)"',
                    r.text,
                    re.I,
                )
            )
            for i, link in enumerate(sorted(links), 1):
                if link.startswith("/"):
                    from urllib.parse import urljoin

                    link = urljoin(page, link)
                data = fetch(scraper, link, referer=page)
                if not data or len(data) < 300:
                    continue
                ext = ".zip" if data[:2] == b"PK" else ".pdf"
                (folder / f"supporting_information_{count+1}{ext}").write_bytes(data)
                count += 1
                if count >= 5:
                    return count
        except Exception:
            pass
    return count


def append_csv(path: Path, row: dict, header: list[str]):
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=header)
        if new:
            w.writeheader()
        w.writerow(row)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    records = parse_ris(RIS_FILE)
    print(f"Parsed {len(records)} records, {sum(1 for r in records if r['doi'])} with DOI")

    wiley_sc = make_scraper()
    acs_sc = make_scraper()
    elsevier_sc = make_scraper()
    default_sc = make_scraper()

    has_w = load_cookies(COOKIE_WILEY, wiley_sc)
    has_a = load_cookies(COOKIE_ACS, acs_sc)
    has_e = load_cookies(COOKIE_ELSEVIER, elsevier_sc)
    print(f"Cookies: Wiley={has_w}, ACS={has_a}, Elsevier={has_e}")

    ok_pdf = ok_si = skip = fail = 0
    header = ["id", "doi", "title", "pdf", "si_count", "source", "note"]

    for rec in records:
        folder = OUT_DIR / safe_folder_name(rec)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "metadata.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        if (folder / "article.pdf").exists():
            skip += 1
            continue

        if not rec["doi"]:
            append_csv(
                FAILED_CSV,
                {"id": rec["id"], "doi": "", "title": rec["title"], "reason": "no_doi"},
                ["id", "doi", "title", "reason"],
            )
            fail += 1
            print(f"[{rec['id']}] SKIP no DOI")
            continue

        print(f"[{rec['id']}] {rec['doi']}")
        success, src, data = try_download_pdf(rec, wiley_sc, acs_sc, elsevier_sc, default_sc)
        si_n = 0
        if success and data:
            (folder / "article.pdf").write_bytes(data)
            ok_pdf += 1
            si_n = try_download_si(rec, folder, wiley_sc, acs_sc, elsevier_sc, default_sc)
            ok_si += min(si_n, 1)
            append_csv(
                LOG_CSV,
                {
                    "id": rec["id"],
                    "doi": rec["doi"],
                    "title": rec["title"][:80],
                    "pdf": "yes",
                    "si_count": si_n,
                    "source": src[:100],
                    "note": "",
                },
                header,
            )
            print(f"  OK pdf, si={si_n}")
        else:
            fail += 1
            append_csv(
                FAILED_CSV,
                {"id": rec["id"], "doi": rec["doi"], "title": rec["title"], "reason": "paywall"},
                ["id", "doi", "title", "reason"],
            )
            print("  FAIL")
        time.sleep(0.6)

    summary = (
        f"\nDone: pdf_ok={ok_pdf}, with_si={ok_si}, skipped={skip}, failed={fail}\n"
        f"Output: {OUT_DIR}\n"
    )
    print(summary)
    (OUT_DIR / "_summary.txt").write_text(summary, encoding="utf-8")


if __name__ == "__main__":
    main()
