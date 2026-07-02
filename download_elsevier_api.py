#!/usr/bin/env python3
"""Download Elsevier papers via Article Retrieval API (XML full text + PDF when entitled)."""

import csv
import json
import re
import time
from pathlib import Path
from urllib.parse import quote

import cloudscraper
import requests as req

BASE = Path(__file__).resolve().parent
RIS = BASE / "savedrecs.ris"
KEY_FILE = BASE / "elsevier_api_key.txt"
OUT = Path(r"C:\Users\A\Desktop\文献挖掘\moc文献")
EMAIL = "moc.literature@proton.me"
LOG = OUT / "_elsevier_api_log.csv"
FAIL = OUT / "_elsevier_api_failed.csv"
TIMEOUT = 90


def load_api_key() -> str:
    key = (KEY_FILE.read_text(encoding="utf-8").strip() if KEY_FILE.exists() else "")
    if not key:
        raise SystemExit(f"Missing API key in {KEY_FILE}")
    return key


def parse_elsevier(path: Path):
    text = path.read_text(encoding="utf-8", errors="replace")
    out = []
    for i, b in enumerate(re.split(r"\nER\s*-\s*\n", text), 1):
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


def is_pdf(b: bytes) -> bool:
    return len(b) > 3000 and b[:4] == b"%PDF"


def pdf_entitled(status: str) -> bool:
    return status and "first page" not in status.lower()


def oa_pdf_urls(doi: str) -> list[str]:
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


def fetch_xml(api_key: str, doi: str) -> tuple[bytes | None, str]:
    url = f"https://api.elsevier.com/content/article/doi/{doi}?view=FULL"
    headers = {"X-ELS-APIKey": api_key, "Accept": "text/xml"}
    try:
        r = req.get(url, headers=headers, timeout=TIMEOUT)
        status = r.headers.get("X-ELS-Status", "")
        if r.status_code == 200 and len(r.content) > 5000 and b"full-text-retrieval-response" in r.content[:2000]:
            return r.content, status or "OK"
    except Exception as e:
        return None, str(e)
    return None, f"http_{r.status_code}" if "r" in dir() else "error"


def fetch_pdf_api(api_key: str, doi: str) -> tuple[bytes | None, str]:
    url = f"https://api.elsevier.com/content/article/doi/{doi}"
    headers = {"X-ELS-APIKey": api_key, "Accept": "application/pdf"}
    try:
        r = req.get(url, headers=headers, timeout=TIMEOUT)
        status = r.headers.get("X-ELS-Status", "")
        if r.status_code == 200 and is_pdf(r.content):
            return r.content, status
    except Exception as e:
        return None, str(e)
    return None, f"http_{r.status_code}" if "r" in dir() else "error"


def append_csv(path: Path, row: dict, header: list[str]):
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=header)
        if new:
            w.writeheader()
        w.writerow(row)


def main():
    api_key = load_api_key()
    OUT.mkdir(parents=True, exist_ok=True)
    records = parse_elsevier(RIS)
    sc = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})

    xml_ok = pdf_ok = pdf_partial = fail = skip = 0
    print(f"Elsevier API batch: {len(records)} records")

    for n, rec in enumerate(records, 1):
        folder = OUT / folder_name(rec)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "metadata.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / "doi.txt").write_text(rec["doi"] + "\n", encoding="utf-8")

        has_pdf = (folder / "article.pdf").exists()
        has_xml = (folder / "article.xml").exists()
        if has_pdf and has_xml:
            skip += 1
            continue

        doi = rec["doi"]
        print(f"[{n}/{len(records)}] {doi}", flush=True)
        result = {"xml": "", "pdf": "", "pdf_source": ""}

        if not has_xml:
            xml_data, xml_status = fetch_xml(api_key, doi)
            if xml_data:
                (folder / "article.xml").write_bytes(xml_data)
                result["xml"] = f"ok ({len(xml_data)//1024} KB, {xml_status})"
                xml_ok += 1
            else:
                result["xml"] = f"fail ({xml_status})"

        if not has_pdf:
            pdf_data, pdf_status = fetch_pdf_api(api_key, doi)
            if pdf_data and pdf_entitled(pdf_status):
                (folder / "article.pdf").write_bytes(pdf_data)
                result["pdf"] = f"ok_api ({len(pdf_data)//1024} KB)"
                result["pdf_source"] = "elsevier_api"
                pdf_ok += 1
            else:
                if pdf_data:
                    pdf_partial += 1
                    (folder / "PDF说明.txt").write_text(
                        "API 返回的 PDF 仅含首页（未关联机构订阅）。已保存 XML 全文；完整 PDF 请通过机构访问或 OA 渠道获取。\n"
                        f"X-ELS-Status: {pdf_status}\n",
                        encoding="utf-8",
                    )
                oa_ok = False
                for url in oa_pdf_urls(doi):
                    try:
                        r = sc.get(url, timeout=120, allow_redirects=True)
                        if is_pdf(r.content):
                            (folder / "article.pdf").write_bytes(r.content)
                            result["pdf"] = f"ok_oa ({len(r.content)//1024} KB)"
                            result["pdf_source"] = url[:120]
                            pdf_ok += 1
                            oa_ok = True
                            break
                    except Exception:
                        pass
                if not oa_ok and not (folder / "article.pdf").exists():
                    result["pdf"] = f"no_full_pdf ({pdf_status or 'n/a'})"

        if result["xml"].startswith("ok") or (folder / "article.pdf").exists():
            append_csv(LOG, {"id": rec["id"], "doi": doi, **result}, ["id", "doi", "xml", "pdf", "pdf_source"])
            print(f"  XML: {result['xml'] or 'skip'} | PDF: {result['pdf'] or 'skip'}", flush=True)
        else:
            fail += 1
            append_csv(FAIL, {"id": rec["id"], "doi": doi, "reason": result["xml"] or result["pdf"]}, ["id", "doi", "reason"])
            print(f"  FAIL", flush=True)

        time.sleep(0.35)

    summary = (
        f"Elsevier API done: xml_ok={xml_ok} pdf_full={pdf_ok} pdf_partial_only={pdf_partial} "
        f"fail={fail} skip={skip}\n"
        f"Note: PDF via API needs institutional entitlement on API key; XML full text downloaded when available.\n"
    )
    print(summary)
    (OUT / "_elsevier_api_summary.txt").write_text(summary, encoding="utf-8")


if __name__ == "__main__":
    main()
