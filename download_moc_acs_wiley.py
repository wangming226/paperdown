#!/usr/bin/env python3
"""Download ACS + Wiley PDFs first, then SI. Output: moc文献"""

import csv
import http.cookiejar
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import cloudscraper

BASE_DIR = Path(__file__).resolve().parent
RIS_FILE = BASE_DIR / "savedrecs.ris"
OUT_DIR = Path(r"C:\Users\A\Desktop\文献挖掘\moc文献")
COOKIE_WILEY = BASE_DIR / "onlinelibrary.wiley.com_cookies.txt"
COOKIE_ACS = BASE_DIR / "pubs.acs.org_cookies.txt"
LOG_CSV = OUT_DIR / "_download_log.csv"
FAILED_CSV = OUT_DIR / "_failed.csv"
PROGRESS = OUT_DIR / "_progress.txt"
PREFIXES = ("10.1002/", "10.1021/")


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

        doi = field("DO").lower()
        if not doi.startswith(PREFIXES):
            continue
        records.append(
            {
                "id": i,
                "doi": doi,
                "title": field("TI"),
                "year": field("PY"),
                "type": field("M3"),
                "journal": field("T2"),
                "publisher": "Wiley" if doi.startswith("10.1002/") else "ACS",
            }
        )
    return records


def folder_name(rec: dict) -> str:
    slug = rec["doi"].replace("/", "_").replace(".", "_")
    return f"{rec['id']:04d}_{slug}"[:120]


def is_pdf(data: bytes) -> bool:
    return len(data) > 3000 and (data[:4] == b"%PDF" or b"%PDF" in data[:4096])


def make_scraper(cookie_path: Path):
    sc = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True}
    )
    jar = http.cookiejar.MozillaCookieJar(str(cookie_path))
    jar.load(ignore_discard=True, ignore_expires=True)
    sc.cookies = jar
    return sc


def download_pdf(sc, doi: str, retries: int = 3) -> tuple[bytes | None, str]:
    if doi.startswith("10.1002/"):
        urls = [
            f"https://onlinelibrary.wiley.com/doi/pdfdirect/{doi}",
            f"https://onlinelibrary.wiley.com/doi/pdf/{doi}",
        ]
        referer = f"https://onlinelibrary.wiley.com/doi/full/{doi}"
    else:
        urls = [
            f"https://pubs.acs.org/doi/pdf/{doi}",
            f"https://pubs.acs.org/doi/pdfdirect/{doi}?ref=article_openPDF",
        ]
        referer = f"https://pubs.acs.org/doi/full/{doi}"

    for attempt in range(retries):
        for url in urls:
            try:
                r = sc.get(url, timeout=90, headers={"Referer": referer}, allow_redirects=True)
                if r.status_code == 200 and is_pdf(r.content):
                    return r.content, url
            except Exception:
                pass
        time.sleep(1.5 * (attempt + 1))
    return None, ""


def has_si(folder: Path) -> bool:
    return any(folder.glob("supporting_information*"))


def download_wiley_si(sc, doi: str, folder: Path) -> int:
    page = f"https://onlinelibrary.wiley.com/doi/full/{doi}"
    try:
        r = sc.get(page, timeout=30, headers={"Referer": "https://onlinelibrary.wiley.com/"})
        if r.status_code != 200:
            return 0
        links = set()
        for pat in [
            r'href="(https://onlinelibrary\.wiley\.com/action/downloadSupplement\?[^"]+)"',
            r'href="(/action/downloadSupplement\?[^"]+)"',
            r'href="(https://onlinelibrary\.wiley\.com/doi/suppl/[^"]+)"',
            r'href="(/doi/suppl/[^"]+)"',
        ]:
            links.update(re.findall(pat, r.text, re.I))
        count = 0
        for link in sorted(links)[:8]:
            url = urljoin(page, link)
            try:
                sr = sc.get(url, timeout=30, headers={"Referer": page})
                if sr.status_code == 200 and len(sr.content) > 500:
                    ext = ".zip" if sr.content[:2] == b"PK" else ".pdf" if is_pdf(sr.content) else ".dat"
                    (folder / f"supporting_information_{count + 1}{ext}").write_bytes(sr.content)
                    count += 1
            except Exception:
                pass
        return count
    except Exception:
        return 0


def download_acs_si(sc, doi: str, folder: Path) -> int:
    page = f"https://pubs.acs.org/doi/full/{doi}"
    try:
        r = sc.get(page, timeout=30, headers={"Referer": "https://pubs.acs.org/"})
        if r.status_code != 200:
            return 0
        links = set()
        for pat in [
            r'href="(/doi/suppl/[^"]+)"',
            r'href="(https://pubs\.acs\.org/doi/suppl/[^"]+)"',
            r'href="([^"]*suppl_file[^"]*)"',
        ]:
            links.update(re.findall(pat, r.text, re.I))
        count = 0
        for link in sorted(links)[:8]:
            url = urljoin(page, link)
            try:
                sr = sc.get(url, timeout=30, headers={"Referer": page})
                if sr.status_code == 200 and len(sr.content) > 500:
                    if sr.content[:2] == b"PK" or is_pdf(sr.content):
                        ext = ".zip" if sr.content[:2] == b"PK" else ".pdf"
                        (folder / f"supporting_information_{count + 1}{ext}").write_bytes(sr.content)
                        count += 1
            except Exception:
                pass
        return count
    except Exception:
        return 0


def append_csv(path: Path, row: dict, header: list[str]):
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=header)
        if new:
            w.writeheader()
        w.writerow(row)


def log_progress(msg: str):
    PROGRESS.write_text(msg + "\n", encoding="utf-8")
    print(msg, flush=True)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if not COOKIE_WILEY.exists() or not COOKIE_ACS.exists():
        print("Missing cookies:", COOKIE_WILEY, COOKIE_ACS)
        sys.exit(1)

    records = parse_ris(RIS_FILE)
    wiley_sc = make_scraper(COOKIE_WILEY)
    acs_sc = make_scraper(COOKIE_ACS)
    total = len(records)
    log_progress(f"START ACS+Wiley total={total} output={OUT_DIR}")

    # Phase 1: PDF
    pdf_ok = pdf_skip = pdf_fail = 0
    for n, rec in enumerate(records, 1):
        folder = OUT_DIR / folder_name(rec)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "metadata.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / "doi.txt").write_text(rec["doi"] + "\n", encoding="utf-8")

        if (folder / "article.pdf").exists():
            pdf_skip += 1
            continue

        sc = wiley_sc if rec["publisher"] == "Wiley" else acs_sc
        log_progress(f"[PDF {n}/{total}] {rec['publisher']} {rec['doi']}")
        pdf, src = download_pdf(sc, rec["doi"])
        if pdf:
            (folder / "article.pdf").write_bytes(pdf)
            pdf_ok += 1
            log_progress(f"  OK {len(pdf)//1024} KB")
        else:
            pdf_fail += 1
            append_csv(
                FAILED_CSV,
                {"id": rec["id"], "doi": rec["doi"], "publisher": rec["publisher"], "reason": "pdf_failed"},
                ["id", "doi", "publisher", "reason"],
            )
            log_progress("  FAIL")
        time.sleep(0.4)

    log_progress(f"PHASE1 done: new_pdf={pdf_ok} skip={pdf_skip} fail={pdf_fail}")

    # Phase 2: SI
    si_ok = si_none = 0
    for n, rec in enumerate(records, 1):
        folder = OUT_DIR / folder_name(rec)
        if not (folder / "article.pdf").exists():
            continue
        if has_si(folder):
            continue
        sc = wiley_sc if rec["publisher"] == "Wiley" else acs_sc
        log_progress(f"[SI {n}/{total}] {rec['doi']}")
        si_n = download_wiley_si(sc, rec["doi"], folder) if rec["publisher"] == "Wiley" else download_acs_si(sc, rec["doi"], folder)
        if si_n:
            si_ok += 1
            append_csv(
                LOG_CSV,
                {"id": rec["id"], "doi": rec["doi"], "publisher": rec["publisher"], "pdf": "yes", "si_count": si_n, "source": ""},
                ["id", "doi", "publisher", "pdf", "si_count", "source"],
            )
            log_progress(f"  SI={si_n}")
        else:
            si_none += 1
            (folder / "SI说明.txt").write_text("页面未找到 SI，或该文无 Supporting Information。\n", encoding="utf-8")
        time.sleep(0.3)

    final_pdfs = len(list(OUT_DIR.glob("*/article.pdf")))
    summary = (
        f"DONE ACS+Wiley\n"
        f"pdf_in_folder={final_pdfs}/{total}\n"
        f"phase1_new={pdf_ok} phase1_fail={pdf_fail}\n"
        f"phase2_with_si={si_ok} phase2_no_si={si_none}\n"
    )
    log_progress(summary)
    (OUT_DIR / "_summary.txt").write_text(summary, encoding="utf-8")


if __name__ == "__main__":
    main()
