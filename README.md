# IAS Warszawa – scraper z ulepszonymi regexami i OCR fallback

- **Silniejsze regexy** (warianty zapisu liczb/cen, skróty, PL znaki).
- **OCR fallback** (pdf2image + pytesseract, język polski).

## GitHub Actions
Upload ZIP → Actions → Enable → Run workflow → pobierz Artifacts.

## Lokalnie
```
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python scraper.py
```
Wyniki w `outputs/`.
