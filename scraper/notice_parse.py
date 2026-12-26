"""Read owner / address / lender / amount / legal out of one trustee notice (copied from the Guadalupe scraper)."""
import hashlib
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TODAY_CT = datetime.now(ZoneInfo("America/Chicago")).replace(tzinfo=None)

CITY_RE = r"(NEW\s+BRAUNFELS|SAN\s+ANTONIO|SAN\s+MARCOS|UNIVERSAL\s+CITY|CONVERSE|NEW\s+BERLIN|GERONIMO|STAPLES|LULING|NIXON|SEGUIN|CIBOLO|SCHERTZ|SELMA|MARION|MCQUEENEY|KINGSBURY|ZUEHL)"

INSTRUMENT_RE = re.compile(r"(?:INSTRUMENT\s+NO\.?|Instrument\s+No:?)\s*([A-Z0-9-]{6,20})", re.IGNORECASE)
FILE_NO_RE = re.compile(r"File\s+No\.?:?\s*([A-Z0-9-]{5,20})", re.IGNORECASE)

def flatten(block):
    return re.sub(r"\s+", " ", block.replace("---PAGEBREAK---", " ")).strip()


def clean_city(raw):
    return re.sub(r"\s+", " ", raw).strip().upper()


def clean_street(raw):
    """Drop loan-number / barcode noise that can follow the street text."""
    s = re.sub(r"\s+", " ", raw).strip().rstrip(".,")
    out = []
    for t in s.split(" "):
        digits = sum(ch.isdigit() for ch in t)
        if out and len(t) >= 5 and digits >= len(t) - 1:
            break
        out.append(t)
    return " ".join(out).strip().rstrip(".,") or s


_STREET = r"(\d{1,6}\s+[A-Za-z][A-Za-z0-9 .'&#-]{2,45}?)"
_CITY_ZIP = r"[.,]?\s*" + CITY_RE + r"[.,]?\s*(?:TX|TEXAS)\.?,?\s*(\d{5})"
ADDR_LABEL_RE = re.compile(
    r"(?:Commonly\s+known\s+as|(?:Property|Reported)\s+Address(?:\s*/\s*Mailing\s+Address)?)\s*[:;]?\s*"
    + _STREET + _CITY_ZIP, re.IGNORECASE)
# A bare "123 Name St, CITY, TX 78155" line: the header of many notices, or the "// ADDRESS" page footer.
ADDR_LINE_RE = re.compile(r"^\W*(?:[\w-]+\s*//\s*)?" + _STREET + _CITY_ZIP, re.IGNORECASE | re.MULTILINE)
# Courthouse, trustee and servicer offices that appear in notices but are never the property.
_OFFICE_RE = re.compile(r"COURT\s+ST|BLANCO\s+R|IH[\s-]*10|CONGRESS|DALLAS\s+P|CYPRESS\s+WATERS|SUITE|\bSTE\b|\bPMB\b", re.IGNORECASE)


ZIP_CITY = {"78155": "SEGUIN", "78108": "CIBOLO", "78154": "SCHERTZ", "78124": "MARION",
            "78130": "NEW BRAUNFELS", "78666": "SAN MARCOS"}


def extract_address(block):
    flat = flatten(block)
    for m in ADDR_LABEL_RE.finditer(flat):
        if not _OFFICE_RE.search(m.group(1)):
            return clean_street(m.group(1)), clean_city(m.group(2)), m.group(3), "label"
    m = re.search(r"(?:Property|Reported)\s+Address\s*[:;]?\s*" + _STREET + r"[.,]\s*[A-Za-z!]{3,}[.,]?\s*TX\.?\s*(\d{5})",
                  flat, re.IGNORECASE)
    if m and m.group(2) in ZIP_CITY and not _OFFICE_RE.search(m.group(1)):
        return clean_street(m.group(1)), ZIP_CITY[m.group(2)], m.group(2), "label_zip"
    lines = block.split("\n")
    for part in ("\n".join(lines[:20]), "\n".join(ln for ln in lines if "//" in ln)):
        for m in ADDR_LINE_RE.finditer(part):
            if not _OFFICE_RE.search(m.group(0)):
                return clean_street(m.group(1)), clean_city(m.group(2)), m.group(3), "line"
    return "", "", "", "none"


_OWNER_PATTERNS = [
    r"ORIGINAL MORTGAGOR\s*:\s*(.+?)\s*(?:ORIGINAL MORTGAGEE|MORTGAGE SERV)",
    r"Original Mortgagor\s*/\s*Grantor\s*[:;]\s*(.+?)\s*(?:foreclosure of|Original Beneficiary|Current)",
    r"executed by (.{3,120}?),? and payable",
    r"Grantor\(s\)\s*/\s*Mortg\w*(?:\(s\))?\s*:\s*(.+?)\s*(?:LEGAL DESCRIPTION|Original |PROPERTY)",
    r"Grantor\(s\)\s*:\s*(.+?)\s*(?:Original (?:Trustee|Mortgag|Benefic)|Current|Recording|Trustee\s*:)",
    r"Grantor ?\(?s\)?\s+(.{3,90}?)\s+Deed of Trust Date",
    r"Trustor\(s\)\s*:\s*(.+?)\s*Original",
    r"\bwith (.{3,120}?),? (?:\()?grantor\(s\)",
    r"\bwith (.{3,120}?),? as Grantor\(s\)",
    r"WHEREAS, on [\d/]+,? (.+?),? as Grantor",
    r"WHEREAS, (.{3,120}?) delivered that one certain Deed of Trust",
    r"(?:Deed of Trust|Trust or Contract Lien) executed by (.{3,120}?)(?:,? securing|,? secures|,? securi|,? provides|,? to secure)",
    r"executed by (.{3,100}?),? (?:provides|securing|secures|to secure)",
    r"executed by ([A-Z][A-Z .,'&-]{5,100}?) \d\. ",
    r"\bGrantor\s*:\s*(.+?)\s*(?:Trustee|Lender|Substitute|Recorded|of Guadalupe|Secures)",
    r"Borrower\s*:?\s+([A-Z][A-Z .'-]{5,60}?) became indebted",
    r", ([A-Z][A-Z .'-]{5,60}?) \(\"Borrower\"\) became",
    r"WHEREAS, ([A-Z][A-Z .'-]{5,60}?) \(\"Borrower\"\)",
]

_DESCRIPTORS = [
    r"\bwho acquired\b.*$", r",?\s*\bjoined\b.*$", r",?\s*\bas\b.*$",
    r",?\s*\bsolely\b.*$",
    r",?\s*\b(?:a )?(?:husband and wife|wife and husband|wife and wife|married to each other|married couple)\b",
    r",?\s*\b(?:an? )?(?:un)?(?:married|single)\s+(?:man|woman|person)\b",
    r",?\s*\bunmarried\b", r",\s*(?:wife|husband)\b",
]


def clean_owner(raw):
    s = re.sub(r"\s+", " ", raw or "").strip()
    s = re.sub(r"\([^)]*\)", "", s)                     # ("Borrower")
    s = re.sub(r"(?<=[A-Z])1(?=[A-Z])", "I", s)          # OCR: YZAGU1RRE
    s = re.sub(r"(?<=[A-KM-Z])l(?=[A-Z])", "I", s)       # OCR: MlCHELLE
    s = re.sub(r"^(?:o?puty|oeputy|deputy)\s+", "", s, flags=re.IGNORECASE)   # clerk stamp bleed
    s = re.sub(r"^(?:[A-Z][a-z]+ \d{1,2}, ?\d{4}|[\dIl ]{1,3}/\s?\d{1,2}/\d{4})\s+", "", s)
    for pat in _DESCRIPTORS:
        s = re.sub(pat, "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*;\s*", " and ", s)
    s = re.sub(r"\s+", " ", s).strip(" ,.&")
    s = re.sub(r"\s+and$", "", s, flags=re.IGNORECASE).strip(" ,.")
    if not (5 <= len(s) <= 80) or re.search(r"\d", s) or len(s.split()) < 2:
        return ""
    if re.search(r"mortgag|trustee|deed|property|county|lender|beneficiary|\bnote\b|grantor|borrower", s, re.IGNORECASE):
        return ""
    return s


def _owner_two_column(block):
    """"Deed of Trust Date: Grantor(s)/Mortgagor(s):" forms: the names run from the date line down to
    the beneficiary heading."""
    lines = [ln.strip() for ln in block.split("\n")]
    for i, ln in enumerate(lines):
        if re.search(r"Gra\w{1,3}or\(s\s*\)\s*/\s*Mortgagor\(s\)", ln, re.IGNORECASE):
            names = []
            for nxt in lines[i + 1:i + 5]:
                if re.search(r"Beneficiary|Mortgagee|LEGAL", nxt, re.IGNORECASE):
                    break
                names.append(nxt)
            joined = " ".join(names)
            m = re.match(r"^[\dIl ]{1,3}/\s?\d{1,2}\s?/\d{4}\s+(.+)$", joined)
            if m:
                return clean_owner(m.group(1))
    return ""


def extract_owner(block):
    owner = _owner_two_column(block)
    if owner:
        return owner
    flat = flatten(block)
    for pat in _OWNER_PATTERNS:
        for m in re.finditer(pat, flat, re.IGNORECASE):
            owner = clean_owner(m.group(1))
            if owner:
                return owner
    return ""


def extract_lender(block):
    flat = flatten(block)
    patterns = [
        r"([A-Z][A-Za-z0-9 ,.&'-]{3,70}?),? is (?:the )?current mortgagee",
        r"Current Mortgagee\s*:\s*(.+?)\s*(?:Mortgage Servicer|Recording|Property|$)",
        r"([A-Z][A-Za-z0-9 ,.&'-]{3,60}?) is representing the Current",
        r"MORTGAGE SERVICER\s*:\s*(.+?)\s*(?:DEED OF TRUST|Mortgage Servicer|Address|Property)",
        r"payable to the order of (?!Lender)([A-Z][A-Za-z0-9 ,.&'-]{3,60}?(?:LLC|Inc\.?|Bank|Corporation|N\.A\.))",
    ]
    for pat in patterns:
        for m in re.finditer(pat, flat, re.IGNORECASE):
            s = re.split(r"(?<=[a-z]{2})\. ", m.group(1))[-1].strip(" ,.")
            company = re.match(r"(.*?\b(?:LLC|Inc|N\.A\.|Corporation|Company|Association|Bank))\b", s, re.IGNORECASE)
            s = re.sub(r"^A\s+(?=[A-Z]{2,4}\s)", "", company.group(1) if company else s)
            if 3 < len(s) <= 70 and not re.search(r"\d|executed|\bnote\b|blvd|whose|obligation|the sale|mortgage servicer|or less|if not",
                                                 s, re.IGNORECASE):
                return s
    return ""


# "$" often OCRs as "5" and "1" as "I", so amounts are normalized before parsing.
_AMT = r"(?:\(\s*)?(?:US\s*)?[$§]\s*([\dIl][\dIl, ]{2,12}\.\s?\d{2})"
_LOAN_PATTERNS = [
    r"original pr[il1]ncipal (?:\w{3,8} )?[^$§]{0,8}" + _AMT,
    r"original principal (?:amount|sum) of [A-Z0-9/ -]{10,120}?\(\s*(?:US\s*)?[$§]\s*([\d,]+\.\d{2})",
    r"Original Principal(?: Amount)?\s*:?\s*" + _AMT,
    r"original amount\s*(?:of)?\s*" + _AMT,
    r"principal amount\s*(?::\s*o\s*f|of)?\s*" + _AMT,
    r"Note dated [^$]{3,40}? in the amount of\s*" + _AMT,
    r"Deed of Trust Dated:[^$]{3,40}?Amount:\s*" + _AMT,
    r"principal amount of 5(\d{3},\d{3}\.\d{2})",
]


def extract_loan_amount(block):
    flat = flatten(block)
    for pat in _LOAN_PATTERNS:
        m = re.search(pat, flat, re.IGNORECASE)
        if not m:
            continue
        raw = re.sub(r"[ ,]", "", m.group(1)).replace("I", "1").replace("l", "1")
        try:
            value = float(raw)
        except ValueError:
            continue
        if 1000 <= value <= 5000000:
            return f"{value:.2f}"
    return ""


_DATE = r"([A-Za-z]{3,9}\.? ?\d{1,2}, ?\d{4}|\d{1,2}/\d{1,2}/\d{4})"
_DATE_PATTERNS = [
    r"Grantor\(s\s*\)\s*/\s*Mortgagor\(s\):?\s*" + _DATE,
    r"Deed of Trust or Contract Lien dated " + _DATE,
    r"Deed of Trust (?:is )?dated:? " + _DATE,
    r"DEED OF TRUST DATED " + _DATE,
    r"Deed of Trust Date:? " + _DATE,
    r"Deed of Trust Dated:? " + _DATE,
    r"Date:\s*" + _DATE + r"\s*Grantor",
    r"WHEREAS, on " + _DATE,
    r"Deed of Trust (?:\(\"Deed of Trust\"\): )?Dated: " + _DATE,
]


def extract_loan_date(block):
    flat = flatten(block)
    for pat in _DATE_PATTERNS:
        m = re.search(pat, flat, re.IGNORECASE)
        if not m:
            continue
        s = re.sub(r"\s+", " ", m.group(1).replace(".", "")).strip()
        s = re.sub(r",(?=\d)", ", ", s)
        for fmt in ("%m/%d/%Y", "%B %d, %Y", "%b %d, %Y"):
            try:
                d = datetime.strptime(s, fmt)
            except ValueError:
                continue
            if 1980 <= d.year <= TODAY_CT.year:
                return d.strftime("%m/%d/%Y")
    return ""


_LOT_BLOCK_RES = [
    re.compile(r"\bLOT\s+([0-9A-Z]{1,5}),?\s+(?:IN\s+)?BLOCK\s+([0-9A-Za-z]{1,4})\s*[,.]?\s+(.{3,90})", re.IGNORECASE),
]
_SUBDIV_END_RE = re.compile(
    r"\s*(?:,|\.\s|\(|\bACCORDING\b|\bSUBD\w*|\bSUBDM\w*|\bADDITION\b|\bAN ADDITION\b|\bA SUBD|\bSITUATED\b|"
    r"\bIN THE\b|\bIN GUADALUPE\b|\bCITY OF\b|\bGUADALUPE\b|\bPUD\b|\bP\.U\.D|\bUNIT\b|\bPHASE|\bSECTION\b|\bNO\.\s)",
    re.IGNORECASE)
_UNIT_RE = re.compile(r"\b(?:UNIT|PHASES?|SECTION|NO\.)\s*[-#]?\s*([0-9A-Z]{1,3}(?:-[0-9A-Z]{1,3})?)\b", re.IGNORECASE)


_NUMBER_WORDS = {"ONE": "1", "TWO": "2", "THREE": "3", "FOUR": "4", "FIVE": "5", "SIX": "6",
                 "SEVEN": "7", "EIGHT": "8", "NINE": "9", "TEN": "10",
                 "I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6"}


def norm_unit(u):
    """'1B', 'IB', '-E3', '3-A', 'TWO' and 'II' compare as 1B, 1B, E3, 3A, 2 and 2."""
    u = re.sub(r"[^0-9A-Z]", "", (u or "").upper())
    u = _NUMBER_WORDS.get(u, u)
    if re.fullmatch(r"I[A-Z]?", u):
        u = "1" + u[1:]
    return u.lstrip("0")


def extract_legal_lot_block(block):
    """(lot, block, subdivision, unit) from the platted legal description, or (None,)*4."""
    flat = flatten(block)
    for rx in _LOT_BLOCK_RES:
        for m in rx.finditer(flat):
            lot, blk, rest = m.group(1).upper(), m.group(2).upper(), m.group(3)
            if blk == "L":
                blk = "1"
            rest = re.sub(r"^(?:OF\s+)?(?:(?:THE\s+)?(?:FINAL|AMENDING)\s+PLAT\s+OF\s+)?(?:THE\s+)?", "", rest, flags=re.IGNORECASE)
            end = _SUBDIV_END_RE.search(rest)
            name = (rest[:end.start()] if end else rest[:50]).strip(" -,.")
            if re.match(r"(?:OF\s+)?(?:NEW )?CITY BLOCK", name, re.IGNORECASE) or len(name) < 3:
                continue
            unit = _UNIT_RE.search(rest[:90])
            return lot, blk, name, (unit.group(1) if unit else "")
    return None, None, None, None


def notice_key(block):
    """Fingerprint of a notice's own opening text: the same PDF pages give the same key on every
    run, even for scans too poor to read."""
    return hashlib.sha1(re.sub(r"[^A-Z0-9]", "", block.upper())[:1500].encode()).hexdigest()[:12]


def extract_doc_number(block, sale_date, idx):
    m = INSTRUMENT_RE.search(block)
    if m and re.search(r"\d{4}", m.group(1)):
        return m.group(1)
    m = FILE_NO_RE.search(block)
    if m and re.search(r"\d{4}", m.group(1)):
        return m.group(1)
    # Built from the notice's own text, not its position, so the id does not shift
    # when the county adds notices to the same PDF.
    return f"GDL-{sale_date.strftime('%Y%m%d')}-{notice_key(block)[:8]}"
