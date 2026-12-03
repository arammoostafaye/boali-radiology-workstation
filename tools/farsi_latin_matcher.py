#!/usr/bin/env python3
"""
Farsi-to-Latin & Phonetic Fuzzy Matcher for Hospital PACS Worklists.
Specifically handles Iranian hospital radiology registration quirks:
  - Last name first, first name second (e.g. MEHRSHAD SHILAN vs MEHRSHAD^SHILAN)
  - Varied Fingilish transliterations (ee/i, oo/u, a/e/o, sh, kh, gh, etc.)
  - Common separators (^, ., _, -, /)
  - Jalali (Solar Hijri) to Gregorian date synchronization
"""

import re
import difflib

# Persian character phonetic map
FARSI_TO_LATIN = {
    'ا': ['a', 'e', 'o', ''],
    'آ': ['a', 'aa'],
    'ب': ['b'],
    'پ': ['p'],
    'ت': ['t'],
    'ث': ['s'],
    'ج': ['j'],
    'چ': ['ch'],
    'ح': ['h'],
    'خ': ['kh', 'x'],
    'د': ['d'],
    'ذ': ['z'],
    'ر': ['r'],
    'ز': ['z'],
    'ژ': ['zh', 'j'],
    'س': ['s'],
    'ش': ['sh'],
    'ص': ['s'],
    'ض': ['z'],
    'ط': ['t'],
    'ظ': ['z'],
    'ع': ['a', 'e', 'o', ''],
    'غ': ['gh', 'q', 'g'],
    'ف': ['f'],
    'ق': ['gh', 'q', 'g'],
    'ک': ['k'],
    'گ': ['g'],
    'ل': ['l'],
    'م': ['m'],
    'ن': ['n'],
    'و': ['v', 'w', 'u', 'oo', 'o'],
    'ه': ['h', 'e', 'a'],
    'ی': ['i', 'y', 'ee', 'e'],
    'ئ': ['e', 'i', 'y', ''],
}

def jalali_to_gregorian(jy: int, jm: int, jd: int) -> tuple[int, int, int]:
    """Accurate Jalali to Gregorian date conversion without external libraries."""
    jy += 1595
    days = -355668 + (365 * jy) + ((jy // 33) * 8) + (((jy % 33) + 3) // 4) + jd
    if jm < 7:
        days += (jm - 1) * 31
    else:
        days += ((jm - 7) * 30) + 186
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    sal_a = [0, 31, ((gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)) and 29 or 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 0
    while gm < 13 and gd > sal_a[gm]:
        gd -= sal_a[gm]
        gm += 1
    return gy, gm, gd


def parse_date_str(raw_date: str) -> tuple[str, str] | None:
    """Parses date string (e.g. '13/06/1403' or '1403/06/13') and returns
    both normalized Jalali string ('1403-06-13') and Gregorian string ('2024-09-03').
    """
    m = re.findall(r'\d+', raw_date)
    if len(m) != 3:
        return None
    # Figure out year, month, day
    parts = [int(x) for x in m]
    if parts[0] > 1000:
        y, m_val, d = parts[0], parts[1], parts[2]
    elif parts[2] > 1000:
        d, m_val, y = parts[0], parts[1], parts[2]
    else:
        return None

    # Fix typo in year if recorded as 1404 instead of 1403 or vice versa
    jalali_str = f"{y:04d}-{m_val:02d}-{d:02d}"
    try:
        gy, gm, gd = jalali_to_gregorian(y, m_val, d)
        gregorian_str = f"{gy:04d}-{gm:02d}-{gd:02d}"
    except Exception:
        gregorian_str = ""
    return jalali_str, gregorian_str


def normalize_latin_phonetics(s: str) -> str:
    """Canonical phonetic reduction for PACS names."""
    s = s.lower().strip()
    # Replace PACS delimiters (^, ., _, -, /, comma) with space
    s = re.sub(r'[\^_\.\-\/,\+]+', ' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    
    # Common transliteration equivalents
    s = s.replace('kh', 'x').replace('gh', 'q')
    s = s.replace('ee', 'i').replace('oo', 'u')
    s = s.replace('aa', 'a')
    s = s.replace('ck', 'k')
    # Double letter reduction (e.g. shillan -> shilan)
    s = re.sub(r'(.)\1+', r'\1', s)
    return s


def farsi_to_base_latin(farsi_str: str) -> str:
    """Generates standard primary Latin representation from Persian text."""
    res = []
    for ch in farsi_str.strip():
        if ch in FARSI_TO_LATIN:
            res.append(FARSI_TO_LATIN[ch][0])
        elif ch.isalnum() or ch == ' ':
            res.append(ch)
    return "".join(res)


def match_pacs_patient(farsi_first: str, farsi_last: str, pacs_raw_name: str) -> float:
    """Calculates similarity score (0.0 to 1.0) between Persian name and PACS name,
    taking into account the 'LAST FIRST' DICOM ordering and phonetic spelling variations.
    """
    clean_pacs = normalize_latin_phonetics(pacs_raw_name)
    pacs_tokens = clean_pacs.split()
    if not pacs_tokens:
        return 0.0

    # Primary Latin forms
    lat_first = normalize_latin_phonetics(farsi_to_base_latin(farsi_first))
    lat_last = normalize_latin_phonetics(farsi_to_base_latin(farsi_last))

    # Standard PACS order: Lastname Firstname
    candidate_1 = f"{lat_last} {lat_first}"
    # Alternative order: Firstname Lastname
    candidate_2 = f"{lat_first} {lat_last}"

    score_1 = difflib.SequenceMatcher(None, candidate_1, clean_pacs).ratio()
    score_2 = difflib.SequenceMatcher(None, candidate_2, clean_pacs).ratio()

    # Sub-token checks (especially when patient has middle name or honorific)
    token_scores = []
    for tok in [lat_first, lat_last]:
        if not tok:
            continue
        best_tok = max([difflib.SequenceMatcher(None, tok, p_tok).ratio() for p_tok in pacs_tokens] or [0.0])
        token_scores.append(best_tok)

    combined_token_score = sum(token_scores) / len(token_scores) if token_scores else 0.0

    final_score = max(score_1, score_2, combined_token_score)
    return final_score


if __name__ == "__main__":
    # Self-test with user examples
    f_first = "شیلان"
    f_last = "مهرشاد"
    
    test_pacs_names = [
        "MEHRSHAD^SHILAN",
        "Mehrshad shilan",
        "Mihrshad shelan",
        "Mehrshad shillan",
        "Mehrshad_shilan",
        "Mehrshad.shilan",
        "SHILAN MEHRSHAD",
        "AHMADI MARZIEH",  # completely different person
    ]

    print("=== Testing Fuzzy Phonetic Matcher for Boali Hospital PACS ===")
    print(f"Target Patient: نام: {f_first} | خانوادگی: {f_last}")
    print("-" * 55)
    for p_name in test_pacs_names:
        score = match_pacs_patient(f_first, f_last, p_name)
        status = "MATCH ✓" if score >= 0.78 else "NO MATCH ✗"
        print(f"PACS Name: {p_name:<20} -> Match Score: {score*100:5.1f}% [{status}]")
