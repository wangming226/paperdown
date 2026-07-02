#!/usr/bin/env python3
"""Download Elsevier papers via Unpaywall OA + Playwright fallback; output to moc文献."""

import csv
import http.cookiejar
import json
import re
import time
from pathlib import Path
from urllib.parse import quote

import cloudscraper
import requests as req

BASE = Path(__file__).resolve().parent
RIS = BASE / "savedrecs.ris"
OUT = Path(r"C:\Users\A\Desktop\文献挖掘\moc文献")
COOKIE_SD = BASE / "www.sciencedirect.com_cookies.txt"
EMAIL = "moc.literature@proton.me"
LOG = OUT / "_elsevier_log.csv"
FAIL = OUT / "_elsevier_failed.csv"


def parse_elsevier(path: Path):
    text = path.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"\nER\s*-\s*\n", text)
    out = []
    for i, b in enumerate(blocks, 1):
        if not b.strip():
            continue
        doi_m = re.search(r"^DO\s*-\s*(.+)$", b, re.M)
        if not doi_m:
            continue
        doi = doi_m.group(1).strip().lower()
        if not doi.startswith("10.1016/"):
            continue
        ti = re.search(r"^TI\s*-\s*(.+)$", b, re.M)
        out.append({"id": i, "doi": doi, "title": ti.group(1).strip() if ti else ""})
    return out


def folder_name(rec):
    return f"{rec['id']:04d}_{rec['doi'].replace('/', '_').replace('.', '_')}"[:120]


def is_pdf(b):
    return len(b) > 5000 and b[:4] == b"%PDF"


def oa_urls(doi):
    urls = []
    try:
        r = req.get(f"https://api.unpaywall.org/v2/{quote(doi)}?email={EMAIL}", timeout=25)
        if r.status_code != 200:
            return urls
        for loc in [r.json().get("best_oa_location")] + r.json().get("oa_locations", []):
            if not loc:
                continue
            for k in ("url_for_pdf", "url"):
                u = loc.get(k)
                if u and u not in urls:
                    urls.append(u)
    except Exception:
        pass
    return urls


def try_playwright_pdf(doi: str) -> bytes | None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    pii = None
    try:
        r = req.get(f"https://doi.org/{doi}", allow_redirects=True, timeout=25)
        m = re.search(r"pii/([^/?]+)", r.url)
        if m:
            pii = m.group(1)
    except Exception:
        return None
    if not pii or not COOKIE_SD.exists():
        return None

    jar = http.cookiejar.MozillaCookieJar(str(COOKIE_SD))
    jar.load(ignore_discard=True, ignore_expires=True)
    cookies = [
        {"name": c.name, "value": c.value, "domain": c.domain.lstrip("."), "path": c.path or "/", "secure": bool(c.secure)}
        for c in jar
    ]
    article = f"https://www.sciencedirect.com/science/article/pii/{pii}"
    pdf_url = f"{article}/pdfft?isDTMRedir=true&download=true"

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"
            )
            ctx.add_cookies(cookies)
            page = ctx.new_page()
            page.goto(article, wait_until="domcontentloaded", timeout=90000)
            if "captcha" in page.content().lower():
                browser.close()
                return None
            resp = ctx.request.get(pdf_url, timeout=90000)
            body = resp.body()
            browser.close()
            return body if is_pdf(body) else None
    except Exception:
        return None


def append_csv(path, row, header):
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=header)
        if new:
            w.writeheader()
        w.writerow(row)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    records = parse_elsevier(RIS)
    sc = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})
    print(f"Elsevier records: {len(records)}")
    ok = fail = skip = 0

    for n, rec in enumerate(records, 1):
        folder = OUT / folder_name(rec)
        if (folder / "article.pdf").exists():
            skip += 1
            continue
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "metadata.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / "doi.txt").write_text(rec["doi"] + "\n", encoding="utf-8")
        print(f"[{n}/{len(records)}] {rec['doi']}", flush=True)

        data = None
        src = ""
        for url in oa_urls(rec["doi"]):
            try:
                r = sc.get(url, timeout=120, allow_redirects=True)
                if is_pdf(r.content):
                    data, src = r.content, url
                    break
            except Exception:
                pass

        if not data:
            data = try_playwright_pdf(rec["doi"])
            if data:
                src = "playwright"

        if data:
            (folder / "article.pdf").write_bytes(data)
            ok += 1
            append_csv(LOG, {"id": rec["id"], "doi": rec["doi"], "source": src[:100]}, ["id", "doi", "source"])
            print(f"  OK ({len(data)//1024} KB)", flush=True)
        else:
            fail += 1
            append_csv(FAIL, {"id": rec["id"], "doi": rec["doi"], "reason": "blocked_or_paywall"}, ["id", "doi", "reason"])
            print("  FAIL", flush=True)
        time.sleep(0.5)

    print(f"\nElsevier: ok={ok} fail={fail} skip={skip}")


if __name__ == "__main__":
    main()
