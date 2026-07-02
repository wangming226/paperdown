#!/usr/bin/env python3
"""Continue downloading all available papers from savedrecs.ris -> moc文献."""

import csv
import http.cookiejar
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, urljoin

import cloudscraper
import requests as req

BASE = Path(__file__).resolve().parent
RIS = BASE / "savedrecs.ris"
OUT = Path(r"C:\Users\A\Desktop\文献挖掘\moc文献")
COOKIE_W = BASE / "onlinelibrary.wiley.com_cookies.txt"
COOKIE_A = BASE / "pubs.acs.org_cookies.txt"
EMAIL = "moc.literature@proton.me"
TIMEOUT = 45
LOG = OUT / "_continue_log.csv"
FAIL = OUT / "_continue_failed.csv"
PROG = OUT / "_progress.txt"


def log(msg):
    PROG.write_text(msg + "\n", encoding="utf-8")
    print(msg, flush=True)


def parse_ris():
    text = RIS.read_text(encoding="utf-8", errors="replace")
    recs = []
    for i, b in enumerate(re.split(r"\nER\s*-\s*\n", text), 1):
        if not b.strip():
            continue
        def f(tag):
            m = re.search(rf"^{tag}\s*-\s*(.+)$", b, re.M)
            return m.group(1).strip() if m else ""
        doi = f("DO").lower()
        if not doi:
            continue
        recs.append({"id": i, "doi": doi, "title": f("TI"), "type": f("M3")})
    return recs


def folder_name(rec):
    return f"{rec['id']:04d}_{rec['doi'].replace('/', '_').replace('.', '_')}"[:120]


def is_pdf(b):
    return len(b) > 3000 and (b[:4] == b"%PDF" or b"%PDF" in b[:4096])


def make_sc(path):
    sc = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})
    jar = http.cookiejar.MozillaCookieJar(str(path))
    jar.load(ignore_discard=True, ignore_expires=True)
    sc.cookies = jar
    return sc


def get(sc, url, referer=None):
    try:
        h = {"Referer": referer} if referer else {}
        r = sc.get(url, timeout=TIMEOUT, headers=h, allow_redirects=True)
        if r.status_code == 200 and is_pdf(r.content):
            return r.content
    except Exception:
        pass
    return None


def unpaywall_pdfs(doi):
    urls = []
    try:
        r = req.get(f"https://api.unpaywall.org/v2/{quote(doi)}?email={EMAIL}", timeout=20)
        if r.status_code != 200:
            return urls
        for loc in [r.json().get("best_oa_location")] + r.json().get("oa_locations", []):
            if not loc:
                continue
            for k in ("url_for_pdf", "url"):
                u = loc.get(k)
                if u:
                    urls.append(u)
    except Exception:
        pass
    return urls


def rsc_urls(doi):
    code = doi.split("/")[-1].lower()
    j = code[1:3] if len(code) >= 3 else "cc"
    return [f"https://pubs.rsc.org/en/content/articlepdf/{y}/{j}/{code}" for y in range(2026, 2014, -1)]


def publisher_urls(doi):
    u = []
    if doi.startswith("10.1002/"):
        u += [f"https://onlinelibrary.wiley.com/doi/pdfdirect/{doi}", f"https://onlinelibrary.wiley.com/doi/pdf/{doi}"]
    elif doi.startswith("10.1021/"):
        u += [f"https://pubs.acs.org/doi/pdf/{doi}", f"https://pubs.acs.org/doi/pdfdirect/{doi}?ref=article_openPDF"]
    elif doi.startswith("10.1039/"):
        u += rsc_urls(doi)
    elif doi.startswith("10.1038/"):
        u.append(f"https://www.nature.com/articles/{doi.split('/')[-1]}.pdf")
    elif doi.startswith("10.3390/"):
        m = re.match(r"10\.3390/([a-z]+)(\d+)(\d+)", doi, re.I)
        if m:
            j, vol, art = m.group(1), str(int(m.group(2))), str(int(m.group(3)))
            issn = {"molecules": "1420-3049", "chemistry": "2624-8549"}.get(j.lower(), j)
            u.append(f"https://www.mdpi.com/{issn}/{vol}/3/{art}/pdf")
    u += unpaywall_pdfs(doi)
    return u


def referer(doi, url):
    if "wiley" in url:
        return f"https://onlinelibrary.wiley.com/doi/full/{doi}"
    if "acs.org" in url:
        return f"https://pubs.acs.org/doi/full/{doi}"
    return None


def download_si(sc, doi, folder):
    if doi.startswith("10.1002/"):
        page = f"https://onlinelibrary.wiley.com/doi/full/{doi}"
        pats = [r'href="(https://onlinelibrary\.wiley\.com/action/downloadSupplement\?[^"]+)"', r'href="(/action/downloadSupplement\?[^"]+)"', r'href="(/doi/suppl/[^"]+)"']
    elif doi.startswith("10.1021/"):
        page = f"https://pubs.acs.org/doi/full/{doi}"
        pats = [r'href="(/doi/suppl/[^"]+)"', r'href="(https://pubs\.acs\.org/doi/suppl/[^"]+)"']
    else:
        return 0
    try:
        r = sc.get(page, timeout=30, headers={"Referer": page})
        if r.status_code != 200:
            return 0
        links = set()
        for p in pats:
            links.update(re.findall(p, r.text, re.I))
        n = 0
        for link in sorted(links)[:6]:
            url = urljoin(page, link)
            d = get(sc, url, page)
            if d:
                ext = ".zip" if d[:2] == b"PK" else ".pdf"
                (folder / f"supporting_information_{n+1}{ext}").write_bytes(d)
                n += 1
        return n
    except Exception:
        return 0


def append_csv(path, row, header):
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=header)
        if new:
            w.writeheader()
        w.writerow(row)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if not COOKIE_W.exists() or not COOKIE_A.exists():
        log("Missing cookies")
        sys.exit(1)
    wsc = make_sc(COOKIE_W)
    asc = make_sc(COOKIE_A)
    dsc = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})

    records = parse_ris()
    total = len(records)
    ok = fail = skip = 0
    log(f"START all-available total={total}")

    SKIP_PHASE1 = True  # TODO: revert to False after Phase 2 done

    # Phase 1: PDF for all DOIs
    for n, rec in enumerate(records, 1) if not SKIP_PHASE1 else []:
        folder = OUT / folder_name(rec)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "metadata.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / "doi.txt").write_text(rec["doi"] + "\n", encoding="utf-8")

        if (folder / "article.pdf").exists():
            skip += 1
            continue

        doi = rec["doi"]
        log(f"[{n}/{total}] PDF {doi}")
        sc = wsc if doi.startswith("10.1002/") else asc if doi.startswith("10.1021/") else dsc
        data = src = None
        for url in publisher_urls(doi):
            data = get(sc, url, referer(doi, url))
            if not data and sc is not dsc:
                data = get(dsc, url, referer(doi, url))
            if data:
                src = url
                break

        if data:
            (folder / "article.pdf").write_bytes(data)
            ok += 1
            append_csv(LOG, {"id": rec["id"], "doi": doi, "status": "pdf_ok", "source": src[:100]}, ["id", "doi", "status", "source"])
            log(f"  OK {len(data)//1024} KB")
        else:
            fail += 1
            append_csv(FAIL, {"id": rec["id"], "doi": doi, "reason": "no_pdf"}, ["id", "doi", "reason"])
            log("  FAIL")
        time.sleep(0.35)

    if not SKIP_PHASE1:
        log(f"PHASE1 pdf_new={ok} skip={skip} fail={fail}")

    # Phase 2: SI for Wiley/ACS with PDF
    si_n = 0
    for n, rec in enumerate(records, 1):
        folder = OUT / folder_name(rec)
        if not (folder / "article.pdf").exists():
            continue
        if any(folder.glob("supporting_information*")):
            continue
        doi = rec["doi"]
        if not (doi.startswith("10.1002/") or doi.startswith("10.1021/")):
            continue
        sc = wsc if doi.startswith("10.1002/") else asc
        c = download_si(sc, doi, folder)
        if c:
            si_n += 1
            log(f"SI {doi} -> {c} files")
        else:
            (folder / "SI说明.txt").write_text("未找到 SI 或该文无 Supporting Information。\n", encoding="utf-8")
        time.sleep(0.25)

    final = len(list(OUT.glob("*/article.pdf")))
    summary = f"DONE pdf_total={final}/{total} new_ok={ok} si_papers={si_n}\n"
    log(summary)
    (OUT / "_summary.txt").write_text(summary, encoding="utf-8")


if __name__ == "__main__":
    main()
