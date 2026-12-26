"""
Medina County TX foreclosure leads.

1. medinatx.gov/page/NoticeofTrusteeSales lists, under each sale date, one scanned PDF per property. The link
   text is the legal description (lot / block / subdivision).
2. Each PDF is read with Tesseract (cached per file).
3. The home is found on Medina CAD eSearch by owner name or street address and accepted as confirmed only when
   the lot (and block) on the account matches the county's link text.
Records are only added or updated here. Nothing is removed by date (see removed.py).
"""
import difflib, hashlib, html, io, json, logging, re, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import fitz
import pytesseract
from PIL import Image
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait

import notice_parse as np
from removed import drop_removed

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

PAGE = "https://www.medinatx.gov/page/NoticeofTrusteeSales"
SITE = "https://www.medinatx.gov"
CAD = "https://esearch.medinacad.org/"
RECORDS = Path("dashboard/records.json")
CACHE = Path("data/cache")
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
SUFFIXES = {"JR", "SR", "II", "III", "IV", "AND", "SPOUSE", "HUSBAND", "WIFE", "PRO", "FORMA", "HIS", "HER"}
# words that appear in many legal descriptions and so do not identify a subdivision
GENERIC = {"LOT", "BLOCK", "BLK", "UNIT", "PHASE", "SECTION", "TRACT", "SUBDIVISION", "SUB", "ADDITION", "ESTATES",
           "RANCH", "MEDINA", "THE", "AND", "NEW", "CITY", "ACRES", "LAKE",
           "COUNTY", "TEXAS", "TOWN", "UNRECORDED", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN"}
OWNER_RES = [re.compile(p) for p in (
    r"Grantor(?:\(s\))?(?:\s*/\s*Mortgagor\(s\))?\s*:\s*(?:[\d./ ]{6,12}\s+)?(.{4,110}?)(?=\s*[;,.\"“]?\s*(?:Grantor.s County|Original|Current|Trustee|Lender|Beneficiary|Recording|Recorded|Obligor|\"Trustee))",
    r"BORROWER\s*:\s*(.{4,90}?)\s+PROPERTY",
    r"WHEREAS,? on [A-Za-z]+ \d{1,2}, \d{4}, (.{4,90}?),? (?:A MARRIED|HUSBAND|AS GRANTOR|as Grantor)",
    r"executed by (.{4,90}?),? (?:HUSBAND AND WIFE|A MARRIED|husband and wife|securing)",
)]


def fetch_url(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=180).read()


def sale_pdfs(today):
    """[(sale_date, url, link text)] for every notice listed under an upcoming sale date."""
    page = fetch_url(PAGE).decode("utf-8", "replace")
    page = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    token = re.compile(r'<a[^>]+href="(/upload/page/\d+/\d{2}-\d+\.pdf)"[^>]*>(.*?)</a>'
                       r"|((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4})", re.S)
    sale, out = None, []
    for m in token.finditer(page):
        if m.group(3):
            sale = datetime.strptime(" ".join(m.group(3).replace(",", " ").split()), "%B %d %Y").date()
        elif sale and sale >= today:
            title = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", m.group(2))).split())
            out.append((sale, SITE + m.group(1), title))
    return out


def read_pages(pdf):
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / (hashlib.sha1(pdf).hexdigest()[:16] + ".json")
    if cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))
    pages = []
    for page in fitz.open(stream=pdf, filetype="pdf"):
        text = page.get_text()
        if len(text.strip()) < 200:
            pix = page.get_pixmap(dpi=220, colorspace=fitz.csGRAY)
            text = pytesseract.image_to_string(Image.open(io.BytesIO(pix.tobytes("png"))), config="--psm 6")
        pages.append(text)
    cached.write_text(json.dumps(pages), encoding="utf-8")
    return pages


def get_driver():
    opts = Options()
    for a in ("--headless=new", "--no-sandbox", "--disable-gpu", "--window-size=1280,1600"):
        opts.add_argument(a)
    return webdriver.Chrome(options=opts)


SET = """function setVal(el, v){const s=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
 s.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true}));}
 for (const [n,v] of Object.entries(arguments[0])){const el=document.querySelector('input[name="'+n+'"]'); if(el) setVal(el,v);}
 document.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,clientX:100,clientY:100}));"""


def cad_search(drv, fields):
    """Real-property rows as dicts, or [] when nothing / no answer."""
    drv.get(CAD); time.sleep(2)
    drv.execute_script("const a=Array.from(document.querySelectorAll('a')).find(a=>a.textContent.trim()==='Advanced'); if(a) a.click();")
    time.sleep(1)
    drv.execute_script(SET, fields); time.sleep(0.5)
    drv.execute_script("if (typeof AdvancedSearch === 'function') AdvancedSearch();")
    try:
        WebDriverWait(drv, 25).until(lambda d: "/search/result" in d.current_url)
    except Exception:
        log.warning(f"  CAD gave no result page for {fields}")
        return []
    time.sleep(2.5)
    rows = drv.execute_script("""const t=document.querySelector('table'); if(!t) return [];
      return Array.from(t.querySelectorAll('tbody tr')).map(tr=>Array.from(tr.querySelectorAll('td')).map(td=>td.innerText.trim()));""") or []
    return [{"prop_id": r[2], "owner": r[5], "situs": " ".join(r[7].split()), "legal": r[8], "value": re.sub(r"\D", "", r[9])}
            for r in rows if len(r) > 9 and r[4].upper().startswith("R")]


def name_words(text):
    return {w for w in re.findall(r"[A-Z]{3,}", text.upper()) if w not in SUFFIXES}


def split_situs(situs):
    m = re.match(r"(.+?),\s*([A-Za-z .]+?),?\s+TX\s*(\d{5})?", situs)
    return (m.group(1), m.group(2).strip().title(), m.group(3) or "") if m else (situs, "", "")


def owner_of(block):
    flat = " ".join(block.split())
    for rx in OWNER_RES:
        m = rx.search(flat)
        if m:
            owner = m.group(1)
            break
    else:
        owner = np.extract_owner(block) or ""
    owner = re.split(r"\s+(?:Original\b|AND WIRE\b|\(pro forma)|,\s*(?:A |AN |HUSBAND|husband|A MARRIED)", owner)[0]
    owner = re.split(r"[,\s]+(?:Joined\b|(?:an?\s+)?(?:Single|Married|Unmarried)\b|his wife\b)", owner, flags=re.I)[0]
    return re.sub(r"[^A-Za-z.]+$", "", re.sub(r"^[^A-Za-z]+", "", owner))


def legal_of(block):
    """The lot description written inside the notice. The county's link labels are sometimes one file off,
    so the notice itself is what counts."""
    flat = " ".join(block.split())
    flat = re.sub(r"\b[A-Za-z]+\s*\((\d+)\)", r"\1", flat).replace('"', "").replace("“", "").replace("”", "")
    flat = re.sub(r"\bIN (BLOCK)\b", r"\1", flat, flags=re.I)
    m = re.search(r"\b(?:LOT|TRACT)\s+\d+[A-Z]?\b.{0,90}?(?=,?\s*(?:a subdivision|an addition|in Medina|Medina County|according|as per|$))", flat, re.I)
    if not m:
        m = re.search(r"\b(?:LOT|TRACT)\s+\d+[A-Z]?\b[^.;]{0,70}", flat, re.I)
    return m.group(0).strip(" ,'‘") if m else ""


def lender_of(block, owner):
    lender = re.sub(r"^o\s+", "", np.extract_lender(block) or "")
    return "" if lender[:1].islower() or (owner and owner.split()[-1].lower() in lender.lower()) else lender


def lot_matches(title, legal):
    """True when the account's legal description is the lot the county listed."""
    title, legal = title.upper(), legal.upper()
    words = {w for w in re.findall(r"[A-Z]{3,}", title) if w not in GENERIC}
    have = re.findall(r"[A-Z]{3,}", legal)
    if words and not any(w in legal or difflib.get_close_matches(w, have, 1, 0.8) for w in words):      # scans misread letters
        return False
    lot = re.search(r"\bLOT\s+(\w+)", title)
    if lot:
        if not re.search(rf"\bLOTS?\s+(?:\w+\s*[,&]\s*)*{lot.group(1)}\b", legal):
            return False
        blk = re.search(r"\bBLOCK\s+(\w+)", title)
        return not blk or bool(re.search(rf"\b(?:BLOCK|BLK)\s+{blk.group(1)}\b", legal))
    tract = re.search(r"\bTRACT\s+(\w+)", title)
    if tract:
        return bool(words) and bool(re.search(rf"\b(?:TRACT|LOT)\s+{tract.group(1)}\b", legal))
    acres = re.search(r"([\d.]+)\s+ACRES", title)
    return bool(acres) and acres.group(1).lstrip("0") in legal


def match(drv, owner, street, title):
    """(cad_row, flags). A row is taken only when its lot matches the county's listing."""
    searches = []
    if owner and re.search(r"\b(LLC|INC|LP|LTD|CORP)\b", owner, re.I):
        searches.append({"OwnerName": re.split(r",|\bLLC\b|\bINC\b|\bLP\b|\bLTD\b|\bCORP\b", owner, flags=re.I)[0].strip()})
    elif owner:
        for person in re.split(r"\s+(?:and|AND)\s+|,|&", owner)[:2]:
            words = [w for w in re.split(r"[ .]+", person) if len(w) > 1 and w.upper() not in SUFFIXES]
            if len(words) >= 2:
                searches.append({"OwnerName": f"{words[-1]} {words[0]}"})
                if len(words) > 2:
                    searches.append({"OwnerName": f"{words[-2]} {words[0]}"})
                searches.append({"OwnerName": words[-1]})
    t = street.upper().split()
    if len(t) >= 2 and t[0].isdigit():
        searches.insert(0, {"StreetNumber": t[0], "StreetName": " ".join(t[1:-1]) if len(t) > 2 else t[1]})
    for fields in searches:
        hits = {r["prop_id"]: r for r in cad_search(drv, fields) if lot_matches(title, r["legal"])}
        if len(hits) == 1:
            row = next(iter(hits.values()))
            differs = owner and not (name_words(owner) & name_words(row["owner"]))
            return row, (["OWNER DIFFERS FROM NOTICE - VERIFY"] if differs else [])
    return None, []


def main():
    now = datetime.now(ZoneInfo("America/Chicago"))
    today, run_ts = now.date(), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    existing = {}
    if RECORDS.exists():
        existing = {r["doc_number"]: r for r in json.loads(RECORDS.read_text(encoding="utf-8"))}
    notices = sale_pdfs(today)
    if not notices:
        log.error("No upcoming notices found on the county page -- leaving records as they are")
        return
    log.info(f"{len(notices)} notices listed for upcoming sales")
    drv = get_driver()
    new = 0
    try:
        for sale, url, title in notices:
            doc = "MD-" + url.rsplit("/", 1)[1][:-4]
            rec = existing.get(doc)
            if rec and rec.get("prop_id"):
                rec["sale_date"] = sale.strftime("%m/%d/%Y")
                continue
            try:
                block = "\n".join(read_pages(fetch_url(url)))
            except Exception as e:
                log.warning(f"  could not read {url}: {e}")
                continue
            owner = owner_of(block)
            street, city, zip_, _ = np.extract_address(block)
            inner = legal_of(block)
            if not ({w for w in re.findall(r"[A-Z]{3,}", inner.upper())} - GENERIC):
                inner = ""                                   # no subdivision name in it, not usable
            row, flags = match(drv, owner, street, inner or title)
            if not row and inner:                            # try the county's label too, same owner only
                row, flags = match(drv, owner, street, title)
                row = row if row and name_words(owner) & name_words(row["owner"]) else None
            title = inner or title
            address, legal = street, title
            if row:
                address, city, zip_ = split_situs(row["situs"])
                legal = row["legal"]
            else:
                flags = ["NO ADDRESS - LEGAL DESC ONLY"] if not street else ["ADDRESS FROM NOTICE - VERIFY"]
            fresh = {
                "doc_number": doc, "county": "medina", "type": "NOF", "source": "medina_pdf",
                "owner": (owner or (row["owner"] if row else "")).title(), "address": address, "city": city, "zip": zip_,
                "date_filed": "", "legal_desc": legal, "sale_date": sale.strftime("%m/%d/%Y"), "days_until_sale": None,
                "lender": lender_of(block, owner), "loan_amount": np.extract_loan_amount(block),
                "loan_date": np.extract_loan_date(block), "prop_id": row["prop_id"] if row else "",
                "appraised_value": row["value"] if row else "", "pdf_url": url,
                "ghl_tag": "medina_lead", "dash_dispo": "new", "ghl_pushed": False, "ghl_id": "", "duplicate": False,
                "run_ts": run_ts, "is_new": True, "flags": ["NEW"] + flags, "score": 8 if address else 4,
            }
            if rec:          # seen before without a match: only fill what was blank
                for key, value in fresh.items():
                    if key != "flags" and not rec.get(key):
                        rec[key] = value
                if row:
                    rec["flags"] = fresh["flags"]
            else:
                existing[doc] = fresh
                new += 1
    finally:
        drv.quit()
    for r in existing.values():
        if r.get("sale_date"):
            r["days_until_sale"] = (datetime.strptime(r["sale_date"], "%m/%d/%Y").date() - today).days
    final = drop_removed(sorted(existing.values(), key=lambda r: (r.get("days_until_sale") is None, r.get("days_until_sale") or 0)))
    RECORDS.write_text(json.dumps(final, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info(f"{new} new leads; {len(final)} total")


if __name__ == "__main__":
    main()
