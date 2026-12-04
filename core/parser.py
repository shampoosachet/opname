"""
Parser modul untuk mengekstrak data tabel pivot per tanggal (clipboard / file).
Mendukung format compact dengan sel tanggal kosong di bawah tanggal utama (forward-fill).
"""

import re
import io
import pandas as pd
from datetime import datetime, timedelta

MONTH_NAMES_ID = {
    1: "JANUARI", 2: "FEBRUARI", 3: "MARET", 4: "APRIL",
    5: "MEI", 6: "JUNI", 7: "JULI", 8: "AGUSTUS",
    9: "SEPTEMBER", 10: "OKTOBER", 11: "NOVEMBER", 12: "DESEMBER"
}


def clean_number(val):
    if pd.isna(val) or val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    s = re.sub(r"[^\d\.\,\-]", "", s)
    if not s:
        return 0.0
    # Jika menggunakan format Indonesia/Eropa: 58.349.009 atau 58,349,009
    if "," in s and "." not in s:
        parts = s.split(",")
        if len(parts[-1]) == 3:
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif "." in s and "," not in s:
        parts = s.split(".")
        if len(parts[-1]) == 3:
            s = s.replace(".", "")
    elif "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse_pivot_text(text: str):
    """
    Membaca data pivot dari teks (clipboard paste).
    Mengembalikan dict {ledger_date: {division_code: total}}
    """
    raw_lines = text.splitlines()
    lines = [line.rstrip("\r\n") for line in raw_lines if line.strip()]
    if not lines:
        return {}

    # Cek apakah delimiter tab ada di teks
    if "\t" in "\n".join(lines):
        sep = "\t"
    elif ";" in "\n".join(lines):
        sep = ";"
    elif "," in "\n".join(lines):
        sep = ","
    else:
        sep = None

    if sep:
        try:
            df = pd.read_csv(io.StringIO("\n".join(lines)), sep=sep, header=None, dtype=str)
        except Exception:
            # Fallback manual split
            data = [l.split(sep) for l in lines]
            df = pd.DataFrame(data)
    else:
        # Regex split jika spasi ganda
        data = [re.split(r"\s{2,}", l.strip()) for l in lines]
        df = pd.DataFrame(data)

    return process_dataframe(df)


def parse_pivot_file(uploaded_file):
    """
    Membaca file upload (Excel atau CSV).
    """
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        df = pd.read_csv(uploaded_file, dtype=str, header=None)
    else:
        df = pd.read_excel(uploaded_file, dtype=str, header=None)
    return process_dataframe(df)


def process_dataframe(df: pd.DataFrame):
    """
    Memproses DataFrame, mendeteksi kolom:
    Kolom 0: Tanggal (dengan sel kosong di-ffill)
    Kolom 1: Divisi (02/01, dsb)
    Kolom 2: Total
    """
    if df.empty:
        return {}

    # Cari baris header jika ada
    start_row = 0
    for r_idx in range(min(5, len(df))):
        row_vals = [str(v).lower() for v in df.iloc[r_idx].values if pd.notna(v)]
        if any("tgl" in v or "tanggal" in v or "date" in v for v in row_vals):
            start_row = r_idx + 1
            break

    data_df = df.iloc[start_row:].copy().reset_index(drop=True)

    # Kolom mapping
    num_cols = data_df.shape[1]
    if num_cols >= 3:
        col_tgl_idx = 0
        col_div_idx = 1
        col_tot_idx = 2
    elif num_cols == 2:
        col_tgl_idx = None
        col_div_idx = 0
        col_tot_idx = 1
    else:
        return {}

    records = {}
    current_date = "DEFAULT"

    for _, row in data_df.iterrows():
        tgl_raw = row[col_tgl_idx] if col_tgl_idx is not None else None
        div_raw = row[col_div_idx] if pd.notna(row[col_div_idx]) else ""
        tot_raw = row[col_tot_idx] if pd.notna(row[col_tot_idx]) else None

        tgl_str = str(tgl_raw).strip() if pd.notna(tgl_raw) and str(tgl_raw).strip() not in ["nan", "None", ""] else ""
        div_str = str(div_raw).strip()

        # Deteksi jika ada format tanggal
        date_match = re.search(r"(\d{4}[-/]\d{1,2}[-/]\d{1,2})|(\d{1,2}[-/]\d{1,2}[-/]\d{4})", tgl_str)
        if date_match:
            current_date = date_match.group(0)

        # Abaikan baris header atau kosong
        if not div_str or div_str.lower() in ["nan", "none", "", "divisi"]:
            continue

        num_val = clean_number(tot_raw)

        if current_date not in records:
            records[current_date] = {}

        # Normalisasi kode divisi
        div_norm = div_str
        div_m = re.match(r"^(02)/?0?([0-9A-Za-z]+)", div_str)
        if div_m:
            prefix, code = div_m.groups()
            if len(code) == 1 and code.isdigit():
                code = f"0{code}"
            div_norm = f"{prefix}/{code.upper()}"

        records[current_date][div_norm] = num_val

    return records


def get_opname_date_info(ledger_date_str: str):
    """
    Menghitung tanggal opname (T + 1) dari tanggal ledger.
    Mengembalikan: (opname_date_obj, day_num, month_name, search_pattern)
    """
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            dt = datetime.strptime(ledger_date_str, fmt)
            break
        except ValueError:
            dt = None

    if not dt:
        return None, None, None, None

    opname_dt = dt + timedelta(days=1)
    day = opname_dt.day
    month = MONTH_NAMES_ID.get(opname_dt.month, "")
    year = opname_dt.year
    pattern = f"{day} {month} {year}"

    return opname_dt, day, month, pattern


def find_matching_file(available_files: dict, op_dt, day: int, month: str):
    """
    Mencocokkan berkas template Excel berdasarkan tanggal opname dengan batas angka
    agar tanggal satu digit (mis. '7 NOVEMBER') tidak cocok dengan '17 NOVEMBER' atau '27 NOVEMBER'.
    """
    if day is None or not month:
        return None, None

    month_escaped = re.escape(month.upper())
    patterns = []
    if op_dt is not None:
        patterns.append(rf"(?<!\d)0?{day}[\s\-_]+{month_escaped}[\s\-_]+{op_dt.year}(?!\d)")
    patterns.append(rf"(?<!\d)0?{day}[\s\-_]+{month_escaped}(?!\w)")

    for pat in patterns:
        regex = re.compile(pat)
        for fname, fbytes in available_files.items():
            if regex.search(fname.upper()):
                return fname, fbytes

    return None, None


MONTH_ALIAS_MAP = {
    "JANUARI": 1, "JAN": 1,
    "FEBRUARI": 2, "FEB": 2,
    "MARET": 3, "MAR": 3,
    "APRIL": 4, "APR": 4,
    "MEI": 5,
    "JUNI": 6, "JUN": 6,
    "JULI": 7, "JUL": 7,
    "AGUSTUS": 8, "AGU": 8, "AGS": 8,
    "SEPTEMBER": 9, "SEPT": 9, "SEP": 9,
    "OKTOBER": 10, "OKT": 10,
    "NOVEMBER": 11, "NOV": 11,
    "DESEMBER": 12, "DES": 12,
}


def parse_ledger_date(ledger_date_str: str):
    """
    Mengurai string tanggal ledger menjadi objek datetime, atau None jika tidak valid.
    """
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(ledger_date_str, fmt)
        except ValueError:
            continue
    return None


def extract_date_from_filename(fname: str, default_year: int = None):
    """
    Mengekstrak tanggal opname dari nama file template (mis. 'OPNAME KASIR 9 NOVEMBER 2026 PASURUAN.xlsx').
    Mengembalikan: (opname_dt, day, full_month_name) atau (None, None, None).
    """
    months_pattern = "|".join(sorted(MONTH_ALIAS_MAP.keys(), key=len, reverse=True))
    regex = re.compile(rf"(?<!\d)(\d{{1,2}})[\s\-_]+({months_pattern})(?:[\s\-_]+(\d{{4}}))?(?!\d)")
    match = regex.search(fname.upper())
    if not match:
        return None, None, None

    day = int(match.group(1))
    month_token = match.group(2)
    month_num = MONTH_ALIAS_MAP.get(month_token)
    year = int(match.group(3)) if match.group(3) else default_year

    if not month_num or not year:
        return None, None, None

    try:
        opname_dt = datetime(year, month_num, day)
    except ValueError:
        return None, None, None

    return opname_dt, day, MONTH_NAMES_ID[month_num]


def match_files_to_pivot(available_files: dict, pivot_data: dict, max_holiday_gap: int = 4):
    """
    Mencocokkan file template Excel terhadap data pivot dengan 2 tahap:
    1. Exact T-1 (tanggal data = tanggal opname - 1 hari).
    2. Fallback akhir pekan / hari libur (data terbaru yang belum diklaim dengan selisih 2..max_holiday_gap hari).
    Mengembalikan: (matches_sorted_chronologically, unmatched_files)
    """
    parsed_ledger = {}
    for ledger_str in pivot_data:
        dt = parse_ledger_date(ledger_str)
        if dt is not None:
            parsed_ledger[dt] = ledger_str

    default_year = next(iter(parsed_ledger)).year if parsed_ledger else None

    file_entries = []
    for fname, fbytes in available_files.items():
        op_dt, day, month = extract_date_from_filename(fname, default_year)
        file_entries.append({
            "file_name": fname,
            "bytes": fbytes,
            "opname_dt": op_dt,
            "day": day,
            "month": month,
        })

    # Urutkan file yang memiliki tanggal secara kronologis agar pencocokan deterministik
    dated_entries = sorted(
        [e for e in file_entries if e["opname_dt"] is not None],
        key=lambda e: (e["opname_dt"], e["file_name"]),
    )
    undated_entries = [e for e in file_entries if e["opname_dt"] is None]

    claimed_dates = set()
    matched_by_name = {}

    # Pass 1: Exact T-1
    for entry in dated_entries:
        target_ledger_dt = entry["opname_dt"] - timedelta(days=1)
        if target_ledger_dt in parsed_ledger and target_ledger_dt not in claimed_dates:
            ledger_str = parsed_ledger[target_ledger_dt]
            claimed_dates.add(target_ledger_dt)
            matched_by_name[entry["file_name"]] = {
                **entry,
                "ledger_date": ledger_str,
                "div_records": pivot_data[ledger_str],
            }

    # Pass 2: Fallback akhir pekan / hari libur (2..max_holiday_gap hari sebelumnya)
    for entry in dated_entries:
        if entry["file_name"] in matched_by_name:
            continue
        op_dt = entry["opname_dt"]
        candidates = [
            d for d in parsed_ledger
            if d not in claimed_dates and 2 <= (op_dt - d).days <= max_holiday_gap
        ]
        if candidates:
            best_dt = max(candidates)
            ledger_str = parsed_ledger[best_dt]
            claimed_dates.add(best_dt)
            matched_by_name[entry["file_name"]] = {
                **entry,
                "ledger_date": ledger_str,
                "div_records": pivot_data[ledger_str],
            }

    # Fallback: jika hanya ada 1 file dan 1 tanggal pivot dan belum ada yang cocok
    if not matched_by_name and len(available_files) == 1 and len(pivot_data) == 1:
        entry = file_entries[0]
        ledger_str, div_records = next(iter(pivot_data.items()))
        matched_by_name[entry["file_name"]] = {
            **entry,
            "ledger_date": ledger_str,
            "div_records": div_records,
        }

    matches = sorted(
        matched_by_name.values(),
        key=lambda m: (m["opname_dt"] or datetime.max, m["file_name"]),
    )
    unmatched_files = [
        e["file_name"]
        for e in (dated_entries + undated_entries)
        if e["file_name"] not in matched_by_name
    ]

    return matches, unmatched_files
