import re
import io
import os
import json
import time
import pathlib
import datetime
import requests
import pdfplumber
from bs4 import BeautifulSoup
import pandas as pd
from dateparser import parse as parse_date

try:
    from pdf2image import convert_from_bytes
    import pytesseract
    OCR_AVAILABLE = True
except Exception:
    OCR_AVAILABLE = False

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; IAS-WA-scraper/2.0)"}
BASE = "https://www.mazowieckie.kas.gov.pl"
OUTDIR = pathlib.Path("outputs")
OUTDIR.mkdir(parents=True, exist_ok=True)
US_PAGES_FILE = "us_pages.json"

NUM = r"([0-9][0-9\s\u00A0]*?(?:[,.][0-9]{1,2})?)"
ZL = r"(?:zł|PLN)?"
RE_SZAC = re.compile(r"(?:warto(?:ść)?\s*szacunkowa|cena\s*szacunkowa)\s*[:\-]?\s*"+NUM+r"\s*"+ZL, re.I)
RE_WYW  = re.compile(r"(?:cena\s*wywo(?:ławcza|łania)?|cena\s*wywoławcza)\s*[:\-]?\s*"+NUM+r"\s*"+ZL, re.I)
RE_SPRZ = re.compile(r"(?:cena\s*sprzedaż(?:y)?|sprzedaż\s*z\s*wolnej\s*ręki\s*cena)\s*[:\-]?\s*"+NUM+r"\s*"+ZL, re.I)
RE_WADIUM = re.compile(r"(?:wadium|depozyt)\s*[:\-]?\s*"+NUM+r"\s*"+ZL, re.I)

RE_MARKA = re.compile(
    r"(?:samoch[óo]d|pojazd|marka|model)[^\n]{0,10}.*?(?=(?:cena|warto(?:ść)?\s*szac|nr\s*rej|vin|termin|godzina|data|\Z))",
    re.I | re.S
)
RE_NRREJ = re.compile(r"nr\s*rej\.?\s*([A-Z0-9\s\-]+)", re.I)
RE_VIN   = re.compile(r"\bVIN[:\s]*([A-HJ-NPR-Z0-9]{11,17})\b", re.I)
RE_TERMIN = re.compile(r"(?:termin|licytacji|godzina|data)\s*[:\-]?\s*([0-9\.\-/: ]{6,})", re.I)
RE_VEHICLE_FLAG = re.compile(r"\b(samoch|autobus|bus|ciągnik|ciężar|van|kombi|pickup|skrzyniowy|dostawczy)\b", re.I)

def cleanup_number(s: str):
    if not s: return None
    s = s.replace("\u00A0", " ").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except Exception:
        return None

def get_html(url):
    r = requests.get(url, headers=HEADERS, timeout=40)
    r.raise_for_status()
    return r.text

def find_pdf_links(html):
    soup = BeautifulSoup(html, "html.parser")
    links = []
    for a in soup.select("a[href]"):
        href = a.get("href")
        if not href:
            continue
        if "document_library" in href or href.lower().endswith(".pdf"):
            if href.startswith("/"):
                href = BASE + href
            links.append(href)
    seen = set(); out = []
    for h in links:
        if h not in seen:
            seen.add(h); out.append(h)
    return out

def fetch_pdf_bytes(url):
    r = requests.get(url, headers=HEADERS, timeout=90)
    r.raise_for_status()
    return r.content

def pdf_to_text(pdf_bytes):
    # Try text-first
    try:
        pages = []
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for p in pdf.pages:
                pages.append(p.extract_text() or "")
        text = "\n".join(pages).strip()
        if text and len(text) > 40:
            return text
    except Exception:
        pass
    # OCR fallback
    if OCR_AVAILABLE:
        try:
            images = convert_from_bytes(pdf_bytes, dpi=300)
            texts = []
            for img in images:
                texts.append(pytesseract.image_to_string(img, lang="pol"))
            return "\n".join(texts).strip()
        except Exception as e:
            print(f"[WARN] OCR failed: {e}")
    return ""

def split_items(text):
    parts = re.split(r"\n\s*(?:SAMOCH[ÓO]D|POJAZD|MARKA|MODEL)\b", text, flags=re.I)
    if len(parts) <= 1:
        return [text]
    blocks = []
    for p in parts:
        p = p.strip()
        if len(p) > 150:
            blocks.append(p)
    return blocks or [text]

def parse_item_block(block_text):
    out = {
        "Marka/Model": None,
        "Typ": None,
        "Rok": None,
        "Nr rej.": None,
        "VIN": None,
        "Wartość szacunkowa (PLN)": None,
        "Cena wywoławcza (PLN)": None,
        "Cena sprzedaży (PLN)": None,
        "Wadium (PLN)": None,
        "Termin": None,
    }
    mm = RE_MARKA.search(block_text)
    if mm:
        out["Marka/Model"] = re.sub(r"\s+", " ", mm.group(0)).strip()

    mrok = re.search(r"\b(19|20)\d{2}\b", block_text)
    if mrok:
        try:
            out["Rok"] = int(mrok.group(0))
        except:
            pass

    mrej = RE_NRREJ.search(block_text)
    if mrej:
        out["Nr rej."] = mrej.group(1).strip()
    mvin = RE_VIN.search(block_text)
    if mvin:
        out["VIN"] = mvin.group(1).strip()

    msz = RE_SZAC.search(block_text)
    mwyw = RE_WYW.search(block_text)
    msprz = RE_SPRZ.search(block_text)
    mwad = RE_WADIUM.search(block_text)
    out["Wartość szacunkowa (PLN)"] = cleanup_number(msz.group(1)) if msz else None
    out["Cena wywoławcza (PLN)"] = cleanup_number(mwyw.group(1)) if mwyw else None
    out["Cena sprzedaży (PLN)"] = cleanup_number(msprz.group(1)) if msprz else None
    out["Wadium (PLN)"] = cleanup_number(mwad.group(1)) if mwad else None

    mterm = RE_TERMIN.search(block_text)
    if mterm:
        dt_raw = mterm.group(1)
        dt = parse_date(dt_raw, languages=["pl"])
        out["Termin"] = dt.strftime("%Y-%m-%d %H:%M") if dt else dt_raw.strip()

    return out

def is_vehicle_related(text):
    return RE_VEHICLE_FLAG.search(text) is not None

def scrape_us(name, url):
    print(f"[INFO] {name} -> {url}")
    try:
        html = get_html(url)
    except Exception as e:
        print(f"[WARN] HTML error: {e}")
        return []

    pdf_links = find_pdf_links(html)
    rows = []
    for pdf_url in pdf_links:
        try:
            pdf_bytes = fetch_pdf_bytes(pdf_url)
            txt = pdf_to_text(pdf_bytes)
            if not txt:
                print(f"[WARN] Empty text for {pdf_url}")
                continue
            blocks = split_items(txt)
            for item in blocks:
                if not is_vehicle_related(item):
                    continue
                rec = parse_item_block(item)
                rec.update({"Urząd": name, "PDF": pdf_url})
                if any([rec.get("Marka/Model"),
                        rec.get("Wartość szacunkowa (PLN)"),
                        rec.get("Cena wywoławcza (PLN)"),
                        rec.get("Cena sprzedaży (PLN)") ]):
                    rows.append(rec)
        except Exception as e:
            print(f"[WARN] PDF error for {name}: {e}")
        time.sleep(0.6)
    return rows

def main():
    if not os.path.exists(US_PAGES_FILE):
        raise SystemExit(f"Brak pliku {US_PAGES_FILE}. Dodaj listę urzędów i ich URL-i.")

    with open(US_PAGES_FILE, "r", encoding="utf-8") as f:
        us_pages = json.load(f)

    all_rows = []
    for name, url in us_pages.items():
        rows = scrape_us(name, url)
        all_rows.extend(rows)

    df = pd.DataFrame(all_rows, columns=[
        "Urząd","Marka/Model","Rok","Nr rej.","VIN",
        "Wartość szacunkowa (PLN)","Cena wywoławcza (PLN)","Cena sprzedaży (PLN)",
        "Wadium (PLN)","Termin","PDF"
    ])

    if not df.empty:
        df = df.drop_duplicates(subset=["Urząd","Marka/Model","PDF"], keep="last")

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    csv_path = OUTDIR / f"IAS_Warszawa_samochody_{ts}.csv"
    xlsx_path = OUTDIR / f"IAS_Warszawa_samochody_{ts}.xlsx"

    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    try:
        df.to_excel(xlsx_path, index=False)
    except Exception as e:
        print(f"[WARN] Excel write issue: {e}")

    print(f"[DONE] Zapisano: {csv_path.name} / {xlsx_path.name}")

if __name__ == "__main__":
    main()
