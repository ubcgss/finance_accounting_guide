#--------------------------------------------------------------------------------------------
# File name:         budget_checks.py
# Creation date:     2026-11-25
# Author:            César Landín
# Files used:
#   - User-supplied budget master workbook (.xlsx)
# Files created:
#   - Optional Markdown report file when -o is passed
# Purpose:
#   - Check GSS annual budget master workbooks for formula, parameter, and consistency issues.
#--------------------------------------------------------------------------------------------

import argparse
import calendar
from collections import Counter
import datetime
from pathlib import Path
import re

import openpyxl
from openpyxl.utils import column_index_from_string, coordinate_to_tuple, get_column_letter


#########################################
##  (1): Constants and configuration.  ##
#########################################
# (1.1): Constants required by the public checker specification.
ALLOWED_CONSTANTS = {0, 1, 2, 3, 4, 12, 24, 100}
REQUIRED_LINES = {
    6150: "Employer CPP/EI",
    6160: "WorkSafeBC",
    6200: "Professional & Contracted Services (audit)",
    6500: "Occupancy (Lease Agreement)",
    6550: "Insurance",
    6580: "Bank & Financial Services Fees",
}
DEPT_TAB_RE = r"^\d\d-[A-Z]+$"
CONSOLIDATED = "Consolidated"
ASSUMPTIONS = "Assumptions"
COA_SHEET = "Chart of Accounts - Accounts"
DRIVER_TABS = [
    "FT Staff",
    "RRSP",
    "CPP EI RRSP",
    "WSA HSA",
    "Retention Bonus",
    "Honoraria",
    "PT Commercial",
    "PT Benefits",
    "WL Supporting",
    "720-10",
    "Dept14 Events",
]
PARAM_HEADERS = [
    "Parameter",
    "Value",
    "Status",
    "Valid from",
    "Valid until",
    "Basis",
    "Source",
    "CPI-inflated previous",
    "Notes",
]
REQUIRED_PARAM_HEADERS = {"Parameter", "Value", "Valid from", "Valid until"}
CPI_TOLERANCE = 0.005
MONEY_TOLERANCE = 0.5

# (1.2): Report ordering, human-readable titles, and sheet exclusions.
CHECK_ORDER = (
    "parameters",
    "rolled_forward",
    "hard_coded",
    "consistency",
    "totals",
    "required_lines",
)
CHECK_TITLES = {
    "parameters": "Parameters",
    "rolled_forward": "Rolled-forward formulas",
    "hard_coded": "Hard-coded numbers",
    "consistency": "Internal consistency",
    "totals": "Totals and sheet protection",
    "required_lines": "Required lines",
}
DRIVER_TAB_SET = set(DRIVER_TABS)
MIN_COLUMN_BLOCK_FORMULAS = 3
MIN_COLUMN_FORMULA_SHARE = 0.6
TEXT_DASHES = {"-", "\u2013", "\u2014"}
MONTH_ABBRS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)
MONTH_NAME_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

# (1.3): Totals-row layout, Consolidated tie-out columns, and listing limits.
# Columns D..S (indexes 4..19): Annual Target, 12 months, Annual Budget, prior-year columns.
# Column T (20) holds notes and is never checked.
TOTAL_COLUMNS = tuple(range(4, 20))
# Consolidated is compared with the department tabs in D..P plus R and S (Q is its own sum).
TIE_OUT_COLUMNS = tuple(range(4, 17)) + (18, 19)
ANNUAL_BUDGET_COL = 17
MAX_LISTED_CELLS = 10
# Labels (column B text, upper case) of totals that simply add the coded lines above them.
SIMPLE_TOTAL_LABELS = (
    "TOTAL OPERATING INCOME",
    "TOTAL RESTRICTED INCOME",
    "TOTAL OPERATING EXPENSES",
    "TOTAL RESTRICTED EXPENSES",
)
# Rows that combine two other rows: label -> (operator, first label, second label).
COMPOSITE_ROWS = {
    "TOTAL CONSOLIDATED INCOME": ("+", "TOTAL OPERATING INCOME", "TOTAL RESTRICTED INCOME"),
    "TOTAL CONSOLIDATED EXPENSES": ("+", "TOTAL OPERATING EXPENSES", "TOTAL RESTRICTED EXPENSES"),
    "NET OPERATING INCOME": ("-", "TOTAL OPERATING INCOME", "TOTAL OPERATING EXPENSES"),
    "NET RESTRICTED INCOME": ("-", "TOTAL RESTRICTED INCOME", "TOTAL RESTRICTED EXPENSES"),
    "NET CONSOLIDATED INCOME": ("+", "NET OPERATING INCOME", "NET RESTRICTED INCOME"),
}
# Same-sheet SUM over one column, e.g. SUM(I99:I110); a sheet prefix (with "!") never matches.
COLUMN_SUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])SUM\(\$?([A-Za-z]{1,3})\$?(\d+):\$?([A-Za-z]{1,3})\$?(\d+)\)",
    flags=re.IGNORECASE,
)
# A cell whose whole formula is one SUM over a same-sheet range (after normalize_formula).
WHOLE_SUM_RE = re.compile(r"SUM\(([A-Z]{1,3})(\d+):([A-Z]{1,3})(\d+)\)")


##############################################
##  (2): Shared workbook and cell helpers.  ##
##############################################
# (2.1): Type and value inspection helpers for openpyxl cells.
def is_number(value) -> bool:
    """Return True for numeric values while excluding booleans."""
    # In Python, bool is a subclass of int, so isinstance(True, int) is True.
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def as_int(value) -> int | None:
    """Return an int if value is an integer (or whole float), else None."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def as_date(value) -> datetime.date | None:
    """Normalize openpyxl datetime/date values to a plain date, or None."""
    # datetime is a subclass of date, so check datetime first to strip the time part.
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return None


def cell_formula(cell) -> str | None:
    """Return formula text only when cell.data_type == 'f' (ignore text strings)."""
    if cell.data_type != "f":
        return None
    val = cell.value
    if isinstance(val, str):
        return val
    # Openpyxl wraps dynamic/CSE array formulas in an object with a .text string.
    if hasattr(val, "text") and isinstance(val.text, str):
        return val.text
    return None


def is_empty_value(value) -> bool:
    """Return True if a cell value is None or whitespace-only text."""
    if value is None:
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def format_value(value) -> str:
    """Convert a raw cell value or ArrayFormula into clean display text."""
    if hasattr(value, "text") and isinstance(value.text, str):
        return value.text
    date_val = as_date(value)
    if date_val is not None:
        return date_val.isoformat()
    if value is None:
        return ""
    return str(value)


def format_cell(cell) -> str:
    """Format an openpyxl Cell, preserving formula text when data_type == 'f'."""
    formula = cell_formula(cell)
    if formula is not None:
        return formula
    return format_value(cell.value)


# (2.2): Sheet classification and finding construction helpers.
def is_dept_tab(sheet_name: str) -> bool:
    """Return True for department budget tabs like 10-CORP, excluding 720-10."""
    return re.match(DEPT_TAB_RE, sheet_name) is not None


def is_hard_coded_target_sheet(sheet_name: str) -> bool:
    """Scan only department tabs, Consolidated, and known driver tabs."""
    return (
        is_dept_tab(sheet_name)
        or sheet_name == CONSOLIDATED
        or sheet_name in DRIVER_TAB_SET
    )


def make_finding(
    check: str,
    severity: str,
    sheet: str,
    cell: str,
    code: int | None,
    line: str,
    content: str,
    why: str,
    fix: str,
) -> dict:
    """Build a finding dictionary with the exact required keys."""
    return {
        "check": check,
        "severity": severity,
        "sheet": sheet,
        "cell": cell,
        "code": code,
        "line": line,
        "content": content,
        "why": why,
        "fix": fix,
    }


def row_context(ws, sheet_name: str, row: int) -> tuple[int | None, str]:
    """Extract account code and line label for a row based on sheet layout."""
    if is_dept_tab(sheet_name) or sheet_name == CONSOLIDATED:
        if row >= 4:
            code_val = as_int(ws.cell(row=row, column=2).value)
            return code_val, format_value(ws.cell(row=row, column=3).value).strip()
        return None, ""
    label_val = ws.cell(row=row, column=1).value
    if label_val is None:
        return None, ""
    # format_value renders datetime labels as ISO dates instead of "2022-03-01 00:00:00".
    return None, format_value(label_val).strip()


# (2.3): Formula sanitization and numeric literal extraction.
def strip_strings_and_sheet_prefixes(formula: str) -> str:
    """Remove string literals, sheet prefixes, and _xlfn/_xlws markers."""
    cleaned = re.sub(r'"(?:[^"]|"")*"', " ", formula)
    cleaned = re.sub(r"'(?:[^']|'')*'!", " ", cleaned)
    cleaned = re.sub(r"[A-Za-z_][\w.]*!", " ", cleaned)
    cleaned = re.sub(r"\b(?:_xlfn|_xlws)\.", "", cleaned, flags=re.IGNORECASE)
    return cleaned


IGNORED_INT_ARG_FUNCS = {
    "MID": {2, 3},
    "LEFT": {2, 3},
    "RIGHT": {2, 3},
    "ROUND": {2},
    "ROUNDUP": {2},
    "ROUNDDOWN": {2},
}


def strip_ignored_function_args(cleaned: str) -> str:
    """Blank out integer-literal argument positions for MID/LEFT/RIGHT/ROUND*."""
    chars = list(cleaned)
    func_re = re.compile(
        r"\b(MID|LEFT|RIGHT|ROUND|ROUNDUP|ROUNDDOWN)\(",
        flags=re.IGNORECASE,
    )
    for match in func_re.finditer(cleaned):
        ignored_positions = IGNORED_INT_ARG_FUNCS[match.group(1).upper()]
        depth = 1
        arg_idx = 1
        arg_start = match.end()
        pos = match.end()
        while pos < len(cleaned) and depth > 0:
            ch = cleaned[pos]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    if arg_idx in ignored_positions and re.fullmatch(
                        r"\d+", cleaned[arg_start:pos].strip()
                    ):
                        chars[arg_start:pos] = [" "] * (pos - arg_start)
            elif ch == "," and depth == 1:
                if arg_idx in ignored_positions and re.fullmatch(
                    r"\d+", cleaned[arg_start:pos].strip()
                ):
                    chars[arg_start:pos] = [" "] * (pos - arg_start)
                arg_idx += 1
                arg_start = pos + 1
            pos += 1
    return "".join(chars)


def extract_numeric_literals(formula: str) -> list[tuple[str, float]]:
    """Return unique (raw_text, float_value) numeric literals in a formula."""
    cleaned = strip_strings_and_sheet_prefixes(formula)
    cleaned = re.sub(r"\bDATE(?:VALUE)?\([^()]*\)", " ", cleaned, flags=re.IGNORECASE)
    cleaned = strip_ignored_function_args(cleaned)
    # Remove whole-column, whole-row, and A1 cell references before scanning digits.
    cleaned = re.sub(r"\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}", " ", cleaned)
    cleaned = re.sub(r"\$?\d+:\$?\d+", " ", cleaned)
    cleaned = re.sub(
        r"(?<![A-Za-z0-9_])\$?[A-Za-z]{1,3}\$?\d+(?![A-Za-z0-9_])",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"[A-Za-z][A-Za-z0-9.]*\(", " ", cleaned)

    # Match numbers (including leading-dot decimals like .5) not attached to identifiers;
    # digits in the lookbehind keep the tail of a defined name (EI_rate_2027) from matching.
    pattern = r"(?<![A-Za-z0-9_.])(?:\d+(?:\.\d+)?|\.\d+)(?![A-Za-z_])"
    seen = set()
    literals = []
    for raw in re.findall(pattern, cleaned):
        if raw not in seen:
            seen.add(raw)
            literals.append((raw, float(raw)))
    return literals


##########################################
##  (3): Budget integrity check rules.  ##
##########################################
# (3.1): Rule 1 - Parameters (Assumptions table, Status rules 1-9, unused, out-of-period).
ASSUMPTIONS_REF_RE = re.compile(
    r"(?:'Assumptions'|(?<![A-Za-z0-9_'.\]])Assumptions)!\$?[A-Za-z]{1,3}\$?(\d+)(?!\d)",
    flags=re.IGNORECASE,
)
MONTH_HEADER_RE = re.compile(r"^\s*([A-Za-z]+)\.?(?:[\s,-]+)(\d{4})\s*$")
ASSUMPTIONS_NAME_TARGET_RE = re.compile(
    r"^'?Assumptions'?!\$?([A-Za-z]{1,3})\$?(\d+)$", flags=re.IGNORECASE
)
IDENTIFIER_RE = re.compile(r"(?<![A-Za-z0-9_.$])[A-Za-z_][A-Za-z0-9_.]*(?![A-Za-z0-9_.(])")


def build_assumption_name_map(wb_formulas) -> dict[str, int]:
    """Map lowercased workbook-level defined names to the Assumptions value-column row they point at."""
    if ASSUMPTIONS not in wb_formulas.sheetnames:
        return {}
    header_row, col_map = find_assumptions_header(wb_formulas[ASSUMPTIONS])
    val_col_letter = get_column_letter(col_map["Value"]) if header_row is not None else "B"
    name_map = {}
    for name, defined in wb_formulas.defined_names.items():
        # Only single-cell targets on Assumptions count; ranges, #REF! and other sheets are skipped.
        match = ASSUMPTIONS_NAME_TARGET_RE.match((defined.attr_text or "").strip())
        if match is not None and match.group(1).upper() == val_col_letter:
            name_map[name.casefold()] = int(match.group(2))
    return name_map


def assumption_rows_in(formula: str, name_map: dict[str, int]) -> list[int]:
    """Return unique Assumptions rows a formula uses, by explicit reference or defined name."""
    cleaned = re.sub(r'"(?:[^"]|"")*"', " ", formula)
    rows = [int(m.group(1)) for m in ASSUMPTIONS_REF_RE.finditer(cleaned)]
    if name_map:
        # Dropping sheet prefixes first keeps Honoraria!D30 from reading as the name HONORARIA.
        for token in IDENTIFIER_RE.findall(strip_strings_and_sheet_prefixes(cleaned)):
            if token.casefold() in name_map:
                rows.append(name_map[token.casefold()])
    return list(dict.fromkeys(rows))


def param_base_name(name: str) -> str:
    """Strip one trailing period token (' 2026', ' W2025', ' S2026') so period rows chain."""
    return re.sub(r"\s[WS]?(?:19|20)\d{2}$", "", name.strip(), flags=re.IGNORECASE)


def find_assumptions_header(ws) -> tuple[int | None, dict[str, int]]:
    """Find the parameter header row in rows 1..10 and map headers to columns."""
    max_scan = min(10, ws.max_row)
    for row in range(1, max_scan + 1):
        row_map = {}
        for col in range(1, ws.max_column + 1):
            val = ws.cell(row=row, column=col).value
            if val is not None:
                text = str(val).strip()
                if text in PARAM_HEADERS and text not in row_map:
                    row_map[text] = col
        if REQUIRED_PARAM_HEADERS.issubset(row_map.keys()):
            return row, row_map
    return None, {}


def find_fy_bounds(ws_values) -> tuple[datetime.date | None, datetime.date | None]:
    """Determine fiscal year start and end from 'Fiscal year' row or old fallback."""
    header_row, col_map = find_assumptions_header(ws_values)
    if header_row is not None:
        param_col = col_map["Parameter"]
        vf_col = col_map["Valid from"]
        vu_col = col_map["Valid until"]
        for row in range(header_row + 1, ws_values.max_row + 1):
            label = ws_values.cell(row=row, column=param_col).value
            if label is not None and str(label).strip() == "Fiscal year":
                vf = as_date(ws_values.cell(row=row, column=vf_col).value)
                vu = as_date(ws_values.cell(row=row, column=vu_col).value)
                if vf is not None or vu is not None:
                    return vf, vu

    fy_year = None
    for row in range(1, ws_values.max_row + 1):
        label = ws_values.cell(row=row, column=1).value
        if label is not None and str(label).strip() == "Budget FY Start Year":
            fy_year = as_int(ws_values.cell(row=row, column=2).value)
            break
    if fy_year is None:
        candidate = as_int(ws_values.cell(row=6, column=2).value)
        if candidate is not None and 1900 <= candidate <= 2100:
            fy_year = candidate
    if fy_year is None:
        return None, None
    return datetime.date(fy_year, 6, 1), datetime.date(fy_year + 1, 5, 31)


def find_cpi_for_date(
    cpi_rows: list[tuple[float, datetime.date | None, datetime.date | None]],
    target_date: datetime.date,
) -> float | None:
    """Return the CPI value from the CPI row whose period contains target_date."""
    matches = [
        (val, vf if vf is not None else datetime.date.min)
        for val, vf, vu in cpi_rows
        if (vf is None or vf <= target_date) and (vu is None or target_date <= vu)
    ]
    if not matches:
        return None
    best_val, unused_vf = max(matches, key=lambda item: item[1])
    return best_val


def find_cpi_rate(ws_values) -> float | None:
    """Return the CPI valid at FY start in the new table, or old col A/B fallback."""
    header_row, col_map = find_assumptions_header(ws_values)
    if header_row is not None:
        param_col = col_map["Parameter"]
        val_col = col_map["Value"]
        vf_col = col_map["Valid from"]
        vu_col = col_map["Valid until"]
        cpi_rows = []
        for row in range(header_row + 1, ws_values.max_row + 1):
            label = ws_values.cell(row=row, column=param_col).value
            if label is not None and str(label).strip() == "CPI":
                val = ws_values.cell(row=row, column=val_col).value
                if is_number(val):
                    vf = as_date(ws_values.cell(row=row, column=vf_col).value)
                    vu = as_date(ws_values.cell(row=row, column=vu_col).value)
                    cpi_rows.append((float(val), vf, vu))
        if not cpi_rows:
            return None
        fy_start, unused_end = find_fy_bounds(ws_values)
        if fy_start is not None:
            return find_cpi_for_date(cpi_rows, fy_start)
        return cpi_rows[0][0]

    for row in range(1, ws_values.max_row + 1):
        label = ws_values.cell(row=row, column=1).value
        if label is not None and str(label).strip() == "CPI":
            val = ws_values.cell(row=row, column=2).value
            if is_number(val):
                return float(val)
            return None
    return None


def collect_other_sheet_formulas(wb_formulas) -> list[str]:
    """Gather all formula strings from every sheet other than Assumptions."""
    formulas = []
    for name in wb_formulas.sheetnames:
        if name == ASSUMPTIONS:
            continue
        ws = wb_formulas[name]
        for row_cells in ws.iter_rows():
            for cell in row_cells:
                formula = cell_formula(cell)
                if formula is not None:
                    formulas.append(formula)
    return formulas


def format_param_content(
    value,
    valid_from: datetime.date | None,
    valid_until: datetime.date | None,
) -> str:
    """Format a parameter value together with its validity period."""
    val_str = format_value(value)
    if valid_from is not None and valid_until is not None:
        return f"{val_str} ({valid_from.isoformat()} to {valid_until.isoformat()})"
    if valid_from is not None:
        return f"{val_str} ({valid_from.isoformat()} to open)"
    if valid_until is not None:
        return f"{val_str} (open to {valid_until.isoformat()})"
    return val_str


def parse_month_year(value) -> tuple[int, int] | None:
    """Parse a date or 'Mon YYYY' / 'Month YYYY' text cell into (year, month)."""
    date_val = as_date(value)
    if date_val is not None:
        return (date_val.year, date_val.month)
    if not isinstance(value, str):
        return None
    match = MONTH_HEADER_RE.match(value)
    if not match:
        return None
    month_num = MONTH_NAME_MAP.get(match.group(1).lower())
    year = int(match.group(2))
    if month_num is None or not (1900 <= year <= 2100):
        return None
    return (year, month_num)


def format_col_ranges(cols: list[int], row: int) -> str:
    """Collapse sorted column numbers on one row into Excel range notation."""
    if not cols:
        return ""
    ranges = []
    start = cols[0]
    end = cols[0]
    for col in cols[1:]:
        if col == end + 1:
            end = col
        else:
            ranges.append((start, end))
            start = col
            end = col
    ranges.append((start, end))
    parts = []
    for s_col, e_col in ranges:
        if s_col == e_col:
            parts.append(f"{get_column_letter(s_col)}{row}")
        else:
            parts.append(f"{get_column_letter(s_col)}{row}:{get_column_letter(e_col)}{row}")
    return ", ".join(parts)


def check_out_of_period_usage(
    wb_formulas,
    wb_values,
    param_rows: list[dict],
    fy_start: datetime.date | None,
) -> list[dict]:
    """Flag dept-tab and driver-tab formulas referencing a parameter outside its dates."""
    dated_by_row = {
        entry["row"]: entry
        for entry in param_rows
        if entry["vf"] is not None or entry["vu"] is not None
    }
    if not dated_by_row:
        return []

    name_map = build_assumption_name_map(wb_formulas)
    grouped: dict[tuple[str, int, int], list[tuple[int, int, int, str]]] = {}

    def inspect_formula_cell(
        sheet_name: str,
        row: int,
        col: int,
        year: int,
        month: int,
        formula: str,
    ) -> None:
        matched_rows = assumption_rows_in(formula, name_map)
        if not matched_rows:
            return
        month_start = datetime.date(year, month, 1)
        month_end = datetime.date(year, month, calendar.monthrange(year, month)[1])
        for p_row in matched_rows:
            entry = dated_by_row.get(p_row)
            if entry is None:
                continue
            vf = entry["vf"]
            vu = entry["vu"]
            overlaps = (vf is None or vf <= month_end) and (vu is None or month_start <= vu)
            if not overlaps:
                grouped.setdefault((sheet_name, row, p_row), []).append(
                    (col, year, month, formula)
                )

    for sheet_name in wb_formulas.sheetnames:
        ws_form = wb_formulas[sheet_name]
        ws_val = wb_values[sheet_name]

        if is_dept_tab(sheet_name):
            if fy_start is None:
                continue
            for row in range(4, ws_form.max_row + 1):
                for col in range(5, 17):
                    formula = cell_formula(ws_form.cell(row=row, column=col))
                    if formula is None:
                        continue
                    total_months = (fy_start.year * 12 + (fy_start.month - 1)) + (col - 5)
                    year = total_months // 12
                    month = (total_months % 12) + 1
                    inspect_formula_cell(sheet_name, row, col, year, month, formula)
        elif sheet_name in DRIVER_TAB_SET:
            active_col_months: dict[int, tuple[int, int]] = {}
            for row in range(1, ws_form.max_row + 1):
                row_col_months: dict[int, tuple[int, int]] = {}
                for col in range(1, ws_form.max_column + 1):
                    v_val = ws_val.cell(row=row, column=col).value
                    parsed = parse_month_year(v_val)
                    if parsed is None and v_val is None:
                        parsed = parse_month_year(ws_form.cell(row=row, column=col).value)
                    if parsed is not None:
                        row_col_months[col] = parsed
                if len(row_col_months) >= 3:
                    active_col_months = row_col_months
                    continue
                if not active_col_months:
                    continue
                for col in sorted(active_col_months):
                    formula = cell_formula(ws_form.cell(row=row, column=col))
                    if formula is None:
                        continue
                    year, month = active_col_months[col]
                    inspect_formula_cell(sheet_name, row, col, year, month, formula)

    findings = []
    for (sheet_name, row, p_row), hits in grouped.items():
        hits.sort(key=lambda item: item[0])
        cols = [item[0] for item in hits]
        first_formula = hits[0][3]
        ym_pairs = [(item[1], item[2]) for item in hits]
        min_y, min_m = min(ym_pairs)
        max_y, max_m = max(ym_pairs)
        min_label = f"{MONTH_ABBRS[min_m - 1]} {min_y}"
        max_label = f"{MONTH_ABBRS[max_m - 1]} {max_y}"
        period_label = min_label if (min_y, min_m) == (max_y, max_m) else f"{min_label}-{max_label}"

        entry = dated_by_row[p_row]
        param_name = entry["name"]
        vf_str = entry["vf"].isoformat() if entry["vf"] is not None else "open"
        vu_str = entry["vu"].isoformat() if entry["vu"] is not None else "open"
        code_val, line_name = row_context(wb_formulas[sheet_name], sheet_name, row)

        findings.append(
            make_finding(
                check="parameters",
                severity="high",
                sheet=sheet_name,
                cell=format_col_ranges(cols, row),
                code=code_val,
                line=line_name,
                content=first_formula,
                why=f"Uses {param_name} valid {vf_str} to {vu_str} for {period_label}.",
                fix=f"Link these months to the {param_name} row that covers them.",
            )
        )

    return findings


def check_parameters(wb_formulas, wb_values) -> list[dict]:
    """Run parameter Status rules 1-9, unused-parameter, and out-of-period checks."""
    if ASSUMPTIONS not in wb_formulas.sheetnames:
        return [
            make_finding(
                check="parameters",
                severity="high",
                sheet=ASSUMPTIONS,
                cell="",
                code=None,
                line="",
                content="",
                why="The Assumptions tab is missing from the workbook.",
                fix="Restore the Assumptions tab so budget parameters can be checked.",
            )
        ]

    ws_form = wb_formulas[ASSUMPTIONS]
    ws_val = wb_values[ASSUMPTIONS]
    header_row, col_map = find_assumptions_header(ws_form)
    if header_row is None:
        return [
            make_finding(
                check="parameters",
                severity="high",
                sheet=ASSUMPTIONS,
                cell="",
                code=None,
                line="",
                content="Parameters table not set up yet",
                why=(
                    "The Assumptions tab does not have the Parameters table headers "
                    "(Parameter, Value, Valid from, Valid until)."
                ),
                fix=(
                    "Replace the Assumptions tab with the Parameters table shown on the "
                    "FO guide's Budget Check page (or copy it from the Parameters draft)."
                ),
            )
        ]

    fy_start, fy_end = find_fy_bounds(ws_val)
    param_col = col_map["Parameter"]
    val_col = col_map["Value"]
    vf_col = col_map["Valid from"]
    vu_col = col_map["Valid until"]
    basis_col = col_map.get("Basis")
    source_col = col_map.get("Source")
    val_col_letter = get_column_letter(val_col)

    param_rows = []
    for row in range(header_row + 1, ws_val.max_row + 1):
        param_raw = ws_val.cell(row=row, column=param_col).value
        val_raw = ws_val.cell(row=row, column=val_col).value
        # Rule 1: blank Value (band row) or blank Parameter name, and "Fiscal year" row.
        if is_empty_value(param_raw) or is_empty_value(val_raw):
            continue
        param_name = str(param_raw).strip()
        if param_name == "Fiscal year":
            continue

        vf = as_date(ws_val.cell(row=row, column=vf_col).value)
        vu = as_date(ws_val.cell(row=row, column=vu_col).value)
        basis_raw = ws_val.cell(row=row, column=basis_col).value if basis_col else None
        source_raw = ws_val.cell(row=row, column=source_col).value if source_col else None
        basis = str(basis_raw).strip() if basis_raw is not None else ""
        source = str(source_raw).strip() if source_raw is not None else ""
        is_history = vu is not None and fy_start is not None and vu < fy_start
        param_rows.append(
            {
                "row": row,
                "name": param_name,
                "value": val_raw,
                "vf": vf,
                "vu": vu,
                "basis": basis,
                "source": source,
                "is_history": is_history,
            }
        )

    # Group by base name so period rows ("CPP rate 2026", "CPP rate 2027") chain as one parameter.
    rows_by_name: dict[str, list[dict]] = {}
    for entry in param_rows:
        rows_by_name.setdefault(param_base_name(entry["name"]).casefold(), []).append(entry)

    cpi_rows = [
        (float(entry["value"]), entry["vf"], entry["vu"])
        for entry in rows_by_name.get("cpi", [])
        if is_number(entry["value"])
    ]

    findings = []
    for entry in param_rows:
        # Rule 2: History rows are never flagged.
        if entry["is_history"]:
            continue

        row = entry["row"]
        param_name = entry["name"]
        val_raw = entry["value"]
        vf = entry["vf"]
        vu = entry["vu"]
        basis = entry["basis"]
        source = entry["source"]
        siblings = rows_by_name[param_base_name(param_name).casefold()]
        cell_ref = f"{val_col_letter}{row}"
        content = format_param_content(val_raw, vf, vu)

        prev_entry = None
        if vf is not None:
            earlier = [
                other
                for other in siblings
                if other["row"] != row and other["vf"] is not None and other["vf"] < vf
            ]
            if earlier:
                prev_entry = max(earlier, key=lambda other: other["vf"])

        # Rule 3: Source blank -> "No source" (high).
        if is_empty_value(source):
            findings.append(
                make_finding(
                    check="parameters",
                    severity="high",
                    sheet=ASSUMPTIONS,
                    cell=cell_ref,
                    code=None,
                    line=param_name,
                    content=content,
                    why="No source is listed for this parameter.",
                    fix="Enter the document and clause (contract, rate notice, or HFC decision) in Source.",
                )
            )
        # Rule 4: Lapses before FY end without a contiguous next period -> high.
        elif (
            vu is not None
            and fy_end is not None
            and vu < fy_end
            and not any(
                other["row"] != row and other["vf"] == vu + datetime.timedelta(days=1)
                for other in siblings
            )
        ):
            findings.append(
                make_finding(
                    check="parameters",
                    severity="high",
                    sheet=ASSUMPTIONS,
                    cell=cell_ref,
                    code=None,
                    line=param_name,
                    content=content,
                    why=(
                        f"Lapses before the fiscal year ends ({vu.isoformat()} vs "
                        f"{fy_end.isoformat()}) with no following period."
                    ),
                    fix="Add a row for the next period starting the day after Valid until, or update Valid until.",
                )
            )
        # Rule 5: Starts mid-year without a contiguous prior period -> high.
        elif (
            vf is not None
            and fy_start is not None
            and vf > fy_start
            and not any(
                other["row"] != row and other["vu"] == vf - datetime.timedelta(days=1)
                for other in siblings
            )
        ):
            findings.append(
                make_finding(
                    check="parameters",
                    severity="high",
                    sheet=ASSUMPTIONS,
                    cell=cell_ref,
                    code=None,
                    line=param_name,
                    content=content,
                    why=(
                        f"Starts mid-year ({vf.isoformat()} after {fy_start.isoformat()}) "
                        "with no prior period covering the start of the fiscal year."
                    ),
                    fix="Add a prior-period row ending the day before Valid from, or update Valid from.",
                )
            )
        # Rule 6 & Rule 8: Basis "CPI" checks against CPI-inflated previous period.
        elif basis == "CPI":
            if prev_entry is None:
                findings.append(
                    make_finding(
                        check="parameters",
                        severity="review",
                        sheet=ASSUMPTIONS,
                        cell=cell_ref,
                        code=None,
                        line=param_name,
                        content=content,
                        why="Basis is CPI, but no earlier period exists to check the inflation adjustment.",
                        fix="Add the prior-period row with the same Parameter name, or change Basis.",
                    )
                )
            elif is_number(prev_entry["value"]) and is_number(val_raw):
                cpi_rate = find_cpi_for_date(cpi_rows, vf)
                if cpi_rate is not None:
                    years = round((vf - prev_entry["vf"]).days / 365.25)
                    expected = float(prev_entry["value"]) * ((1.0 + cpi_rate) ** years)
                    if expected == 0:
                        mismatch = abs(float(val_raw)) > CPI_TOLERANCE
                    else:
                        mismatch = abs(float(val_raw) / expected - 1.0) > CPI_TOLERANCE
                    if mismatch:
                        expected_str = (
                            f"{expected:,.2f}" if abs(expected) >= 1 else f"{expected:.4g}"
                        )
                        findings.append(
                            make_finding(
                                check="parameters",
                                severity="high",
                                sheet=ASSUMPTIONS,
                                cell=cell_ref,
                                code=None,
                                line=param_name,
                                content=content,
                                why=(
                                    "Differs from the CPI-inflated previous value "
                                    f"(expected {expected_str})."
                                ),
                                fix="Update Value to the CPI-inflated amount or change Basis if another rule applies.",
                            )
                        )
        # Rule 7: Basis "Estimate" -> review.
        elif basis == "Estimate":
            findings.append(
                make_finding(
                    check="parameters",
                    severity="review",
                    sheet=ASSUMPTIONS,
                    cell=cell_ref,
                    code=None,
                    line=param_name,
                    content=content,
                    why="Basis is Estimate; this value needs confirmation.",
                    fix="Confirm the final rate or quote and update Basis and Source.",
                )
            )

    # Unused active parameters (skip band rows, Fiscal year, and History rows).
    # A parameter is used if any formula points at it explicitly or through a defined name.
    name_map = build_assumption_name_map(wb_formulas)
    used_rows = set()
    for formula in collect_other_sheet_formulas(wb_formulas):
        used_rows.update(assumption_rows_in(formula, name_map))
    unused_params = [
        (entry["row"], entry["name"])
        for entry in param_rows
        if not entry["is_history"] and entry["row"] not in used_rows
    ]

    if unused_params:
        summary_unused = ", ".join(
            f"{label} ({val_col_letter}{r})" for r, label in unused_params
        )
        findings.append(
            make_finding(
                check="parameters",
                severity="review",
                sheet=ASSUMPTIONS,
                cell="",
                code=None,
                line="",
                content="",
                why=f"No budget formula uses these parameters: {summary_unused}.",
                fix="Link the relevant budget lines to these parameters or remove them if unused.",
            )
        )

    findings.extend(check_out_of_period_usage(wb_formulas, wb_values, param_rows, fy_start))
    return findings


# (3.2): Rule 2 - Rolled-forward formulas in department Annual Target (col D).
def find_rolled_forward_cols(formula: str, row: int) -> list[str]:
    """Return R/S column letters referenced on the same row in a formula."""
    cleaned = strip_strings_and_sheet_prefixes(formula)
    return re.findall(
        rf"(?<![A-Z0-9_$])\$?([RS])\$?{row}(?!\d)",
        cleaned,
        flags=re.IGNORECASE,
    )


def check_rolled_forward(wb_formulas, wb_values) -> list[dict]:
    """Flag dept-tab column D formulas that reference same-row col R or S."""
    findings = []
    for sheet_name in wb_formulas.sheetnames:
        if not is_dept_tab(sheet_name):
            continue
        ws = wb_formulas[sheet_name]
        r3_header = str(ws.cell(row=3, column=18).value or "2025-2026 Budget").strip()
        s3_header = str(ws.cell(row=3, column=19).value or "2025-2026 Actuals (Projected)").strip()

        for row in range(4, ws.max_row + 1):
            code_val = as_int(ws.cell(row=row, column=2).value)
            if code_val is None:
                continue
            formula = cell_formula(ws.cell(row=row, column=4))
            if formula is None:
                continue

            rs_matches = find_rolled_forward_cols(formula, row)
            if not rs_matches:
                continue

            literals = extract_numeric_literals(formula)
            bad_literals = [
                (raw, val) for raw, val in literals if val not in ALLOWED_CONSTANTS
            ]
            severity = "high" if bad_literals else "review"

            matched_cols = {col.upper() for col in rs_matches}
            if matched_cols == {"R"}:
                prior_label = f"'{r3_header}'"
            elif matched_cols == {"S"}:
                prior_label = f"'{s3_header}'"
            else:
                prior_label = f"'{r3_header}' and '{s3_header}'"

            if bad_literals:
                raw_list = ", ".join(raw for raw, unused in bad_literals)
                noun = "number" if len(bad_literals) == 1 else "numbers"
                why = (
                    f"Starts from {prior_label} and multiplies by the typed "
                    f"{noun} {raw_list} instead of being calculated for this year."
                )
            else:
                why = (
                    f"Starts from {prior_label} and rolls it forward instead of "
                    "being calculated for this year."
                )

            line_name = str(ws.cell(row=row, column=3).value or "").strip()
            findings.append(
                make_finding(
                    check="rolled_forward",
                    severity=severity,
                    sheet=sheet_name,
                    cell=f"D{row}",
                    code=code_val,
                    line=line_name,
                    content=formula,
                    why=why,
                    fix=(
                        "If a driver tab calculates this line (e.g. FT Staff, Honoraria), "
                        "link to it; if the line has no driver, confirm the roll-forward is "
                        "intended and note it in column T."
                    ),
                )
            )
    return findings


# (3.3): Rule 3 - Hard-coded literals, typed cells among formulas, unlinked parameters.
def collect_assumption_parameters(wb_values) -> list[tuple[int, str, float]]:
    """Collect numeric Assumptions!B values eligible for unlinked-value matching."""
    if ASSUMPTIONS not in wb_values.sheetnames:
        return []
    ws_val = wb_values[ASSUMPTIONS]
    header_row, col_map = find_assumptions_header(ws_val)
    if header_row is not None:
        param_col = col_map["Parameter"]
        val_col = col_map["Value"]
        vu_col = col_map["Valid until"]
        fy_start, unused_end = find_fy_bounds(ws_val)
        start_row = header_row + 1
    else:
        param_col = 1
        val_col = 2
        vu_col = None
        fy_start = None
        start_row = 4

    params = []
    for row in range(start_row, ws_val.max_row + 1):
        val = ws_val.cell(row=row, column=val_col).value
        if not is_number(val):
            continue
        if abs(val) < 50:
            continue
        int_val = as_int(val)
        if int_val is not None and 1900 <= int_val <= 2100:
            continue
        if vu_col is not None and fy_start is not None:
            vu = as_date(ws_val.cell(row=row, column=vu_col).value)
            if vu is not None and vu < fy_start:
                continue
        label = str(ws_val.cell(row=row, column=param_col).value or "").strip()
        params.append((row, label, float(val)))
    return params


def collect_assumption_source_cells(wb_formulas) -> set[tuple[str, str]]:
    """Parse (sheet_casefold, cell_coord) targets pointed to by Assumptions!B formulas."""
    if ASSUMPTIONS not in wb_formulas.sheetnames:
        return set()
    ws_form = wb_formulas[ASSUMPTIONS]
    quoted_re = re.compile(r"'((?:[^']|'')*)'!\$?([A-Za-z]{1,3})\$?(\d+)(?!\d)")
    unquoted_re = re.compile(
        r"(?<![A-Za-z0-9_'])([A-Za-z_][\w.]*)!\$?([A-Za-z]{1,3})\$?(\d+)(?!\d)"
    )
    sources = set()
    for row in range(1, ws_form.max_row + 1):
        formula = cell_formula(ws_form.cell(row=row, column=2))
        if formula is None:
            continue
        cleaned = re.sub(r'"(?:[^"]|"")*"', " ", formula)
        for match in quoted_re.finditer(cleaned):
            target_sheet = match.group(1).replace("''", "'").casefold()
            coord = f"{match.group(2).upper()}{match.group(3)}"
            sources.add((target_sheet, coord))
        without_quoted = quoted_re.sub(" ", cleaned)
        for match in unquoted_re.finditer(without_quoted):
            target_sheet = match.group(1).casefold()
            coord = f"{match.group(2).upper()}{match.group(3)}"
            sources.add((target_sheet, coord))
    return sources


def has_account_code(value) -> bool:
    """Return True if a column B value is a 4-digit account code (int or numeric text)."""
    code = as_int(value)
    if code is None and isinstance(value, str) and value.strip().isdigit():
        code = int(value.strip())
    return code is not None and 1000 <= code <= 9999


def find_matching_parameter(
    number_val: float,
    params: list[tuple[int, str, float]],
) -> tuple[int, str, float] | None:
    """Return the first Assumptions parameter matching number_val within 0.01."""
    for p_row, p_label, p_val in params:
        if abs(number_val - p_val) <= 0.01:
            return (p_row, p_label, p_val)
    return None


def find_typed_among_row_formulas(ws, sheet_name: str) -> list[dict]:
    """Flag typed non-zero numbers in E..P sitting between two formulas on budget line rows."""
    findings = []
    scan_cols = list(range(5, 17))
    for row in range(4, ws.max_row + 1):
        code_val, line_name = row_context(ws, sheet_name, row)
        # Skip non-line rows (e.g. headers, totals, or event tables without an int code).
        if code_val is None:
            continue
        row_cells = [ws.cell(row=row, column=col) for col in scan_cols]
        for idx, col in enumerate(scan_cols):
            cell = row_cells[idx]
            val = cell.value
            if cell_formula(cell) is not None or not is_number(val) or val == 0:
                continue

            left_is_formula = False
            for left_idx in range(idx - 1, -1, -1):
                left_cell = row_cells[left_idx]
                if cell_formula(left_cell) is not None:
                    left_is_formula = True
                    break
                if not is_empty_value(left_cell.value):
                    break
            if not left_is_formula:
                continue

            right_is_formula = False
            for right_idx in range(idx + 1, len(scan_cols)):
                right_cell = row_cells[right_idx]
                if cell_formula(right_cell) is not None:
                    right_is_formula = True
                    break
                if not is_empty_value(right_cell.value):
                    break
            if not right_is_formula:
                continue

            findings.append(
                make_finding(
                    check="hard_coded",
                    severity="high",
                    sheet=sheet_name,
                    cell=f"{get_column_letter(col)}{row}",
                    code=code_val,
                    line=line_name,
                    content=format_value(val),
                    why=(
                        "A typed number sits between formulas in this row, "
                        "so it will not follow changes to the rate it was copied from."
                    ),
                    fix="Replace it with the same formula as its neighbours.",
                )
            )
    return findings


def find_typed_among_column_formulas(ws_form, ws_val, sheet_name: str) -> list[dict]:
    """Flag typed non-zero numbers inside mostly-formula contiguous column blocks."""
    findings = []
    for col in range(1, ws_form.max_column + 1):
        col_letter = get_column_letter(col)
        block_rows = []

        def flush_block() -> None:
            if not block_rows:
                return
            formula_count = 0
            typed_count = 0
            typed_nonzero = []
            for b_row in block_rows:
                f_cell = ws_form.cell(row=b_row, column=col)
                v_val = ws_val.cell(row=b_row, column=col).value
                if cell_formula(f_cell) is not None:
                    # Skip formulas whose cached output is non-empty text (e.g. headers).
                    if not (isinstance(v_val, str) and v_val.strip() != ""):
                        formula_count += 1
                elif is_number(f_cell.value):
                    typed_count += 1
                    if f_cell.value != 0:
                        typed_nonzero.append((b_row, f_cell.value))

            # A typed first numeric row feeding the formula right below it is the seed of a
            # running series; text header rows above it in the block do not count.
            numeric_rows = [
                b_row
                for b_row in block_rows
                if cell_formula(ws_form.cell(row=b_row, column=col)) is not None
                or is_number(ws_form.cell(row=b_row, column=col).value)
            ]
            if len(numeric_rows) > 1 and typed_nonzero and typed_nonzero[0][0] == numeric_rows[0]:
                seed_row = numeric_rows[0]
                below = cell_formula(ws_form.cell(row=seed_row + 1, column=col))
                seed_ref_re = re.compile(
                    rf"(?<![A-Za-z0-9_.:])\$?{col_letter}\$?{seed_row}(?![\d:])"
                )
                if below is not None and seed_ref_re.search(strip_strings_and_sheet_prefixes(below)):
                    typed_nonzero.pop(0)

            numeric_total = formula_count + typed_count
            if (
                formula_count >= MIN_COLUMN_BLOCK_FORMULAS
                and numeric_total > 0
                and (formula_count / numeric_total) >= MIN_COLUMN_FORMULA_SHARE
            ):
                for b_row, num_val in typed_nonzero:
                    code_val, line_name = row_context(ws_form, sheet_name, b_row)
                    findings.append(
                        make_finding(
                            check="hard_coded",
                            severity="high",
                            sheet=sheet_name,
                            cell=f"{col_letter}{b_row}",
                            code=code_val,
                            line=line_name,
                            content=format_value(num_val),
                            why=(
                                "A typed number sits in a mostly-formula column, "
                                "so it will not follow changes to the formula it was copied from."
                            ),
                            fix="Replace it with the same formula as the other rows in this column.",
                        )
                    )
            block_rows.clear()

        for row in range(1, ws_form.max_row + 1):
            f_cell = ws_form.cell(row=row, column=col)
            if cell_formula(f_cell) is None and is_empty_value(f_cell.value):
                flush_block()
            else:
                block_rows.append(row)
        flush_block()
    return findings


def check_hard_coded(wb_formulas, wb_values) -> list[dict]:
    """Run hard-coded formula literal, typed-among-formulas, and parameter-match checks."""
    findings = []
    params = collect_assumption_parameters(wb_values)
    source_cells = collect_assumption_source_cells(wb_formulas)

    for sheet_name in wb_formulas.sheetnames:
        if not is_hard_coded_target_sheet(sheet_name):
            continue
        ws = wb_formulas[sheet_name]
        ws_val = wb_values[sheet_name]
        dept_sheet = is_dept_tab(sheet_name)
        dept_or_cons = dept_sheet or sheet_name == CONSOLIDATED
        start_row = 4 if dept_or_cons else 1

        # (3.3a & 3.3c): Formula literals and unlinked parameter matches.
        for row in range(start_row, ws.max_row + 1):
            code_val, line_name = row_context(ws, sheet_name, row)
            for col in range(1, ws.max_column + 1):
                if dept_or_cons and col in (18, 19, 20):
                    continue
                f_cell = ws.cell(row=row, column=col)
                coord = f"{get_column_letter(col)}{row}"
                formula = cell_formula(f_cell)
                is_source_cell = (sheet_name.casefold(), coord) in source_cells

                if formula is not None:
                    # Rolled-forward formulas already list their literals in rolled_forward.
                    if (
                        dept_sheet
                        and col == 4
                        and row >= 4
                        and code_val is not None
                        and find_rolled_forward_cols(formula, row)
                    ):
                        continue

                    literals = extract_numeric_literals(formula)
                    bad_literals = [
                        (raw, num) for raw, num in literals if num not in ALLOWED_CONSTANTS
                    ]
                    if not bad_literals:
                        continue

                    high_flag = (dept_sheet and 4 <= col <= 16) or any(
                        (not num.is_integer()) or abs(num) >= 1000
                        for unused, num in bad_literals
                    )
                    severity = "high" if high_flag else "review"
                    raw_list = ", ".join(raw for raw, unused in bad_literals)
                    why = (
                        f"Contains the typed number(s) {raw_list} inside the formula; "
                        "if the underlying rate changes, this cell will not update."
                    )
                    fix = (
                        "Move the hard-coded number(s) to the Assumptions tab or a driver "
                        "tab and reference that cell instead."
                    )

                    # Append parameter-match note onto the existing (a) finding if matched.
                    if not is_source_cell:
                        matched_param = None
                        for unused, num in bad_literals:
                            matched_param = find_matching_parameter(num, params)
                            if matched_param is not None:
                                break
                        if matched_param is not None:
                            p_row, p_label, unused = matched_param
                            why += (
                                f" Equals the parameter '{p_label}' (Assumptions!B{p_row}) "
                                "but is typed instead of linked."
                            )
                            fix += f" Link to Assumptions!B{p_row}."

                    findings.append(
                        make_finding(
                            check="hard_coded",
                            severity=severity,
                            sheet=sheet_name,
                            cell=coord,
                            code=code_val,
                            line=line_name,
                            content=formula,
                            why=why,
                            fix=fix,
                        )
                    )
                elif is_number(f_cell.value):
                    # Skip Assumptions source cells and column B account codes on dept/Consolidated.
                    if is_source_cell or (dept_or_cons and col == 2):
                        continue
                    # On dept tabs, only budget-line rows match; workings tables below them do not.
                    if dept_sheet and not has_account_code(ws.cell(row=row, column=2).value):
                        continue
                    matched_param = find_matching_parameter(float(f_cell.value), params)
                    if matched_param is not None:
                        p_row, p_label, unused = matched_param
                        findings.append(
                            make_finding(
                                check="hard_coded",
                                severity="review",
                                sheet=sheet_name,
                                cell=coord,
                                code=code_val,
                                line=line_name,
                                content=format_value(f_cell.value),
                                why=(
                                    f"Equals the parameter '{p_label}' (Assumptions!B{p_row}) "
                                    "but is typed instead of linked."
                                ),
                                fix=f"Link to Assumptions!B{p_row}.",
                            )
                        )

        # (3.3b): Typed non-zero numbers among formulas (row rule on dept/Consolidated, column rule on drivers).
        if dept_or_cons:
            findings.extend(find_typed_among_row_formulas(ws, sheet_name))
        else:
            findings.extend(find_typed_among_column_formulas(ws, ws_val, sheet_name))

    return findings


# (3.4): Rule 4 - Internal consistency (sums, COA codes, text dashes, Consolidated tie-out, external links).
EXTERNAL_REF_RE = re.compile(
    r"\[(?:\d+|[^\]]+\.(?:xlsx|xlsm|xls))\][^\[\]!]+!",
    flags=re.IGNORECASE,
)


def collect_coa_codes(wb_formulas, wb_values) -> set[int] | None:
    """Collect every integer 1000..9999 on the COA sheet, or None if sheet is missing."""
    if COA_SHEET not in wb_formulas.sheetnames:
        return None
    codes = set()
    for wb in (wb_values, wb_formulas):
        ws = wb[COA_SHEET]
        for row_vals in ws.iter_rows(values_only=True):
            for val in row_vals:
                int_val = as_int(val)
                if int_val is not None and 1000 <= int_val <= 9999:
                    codes.add(int_val)
    return codes


def has_missing_cached_values(wb_formulas, wb_values) -> bool:
    """Return True if Consolidated col D has formulas whose cached values are all None."""
    if CONSOLIDATED not in wb_formulas.sheetnames:
        return False
    ws_form = wb_formulas[CONSOLIDATED]
    ws_val = wb_values[CONSOLIDATED]
    line_rows = [
        row
        for row in range(4, ws_form.max_row + 1)
        if as_int(ws_form.cell(row=row, column=2).value) is not None
    ]
    if not line_rows:
        return False
    has_formula = any(
        cell_formula(ws_form.cell(row=row, column=4)) is not None
        for row in line_rows
    )
    all_none = all(ws_val.cell(row=row, column=4).value is None for row in line_rows)
    return has_formula and all_none


def check_external_links(wb_formulas) -> list[dict]:
    """Flag workbook-level external links and formula cells referencing other workbooks."""
    findings = []
    ext_links = getattr(wb_formulas, "_external_links", None)
    if ext_links:
        findings.append(
            make_finding(
                check="consistency",
                severity="high",
                sheet="(workbook)",
                cell="",
                code=None,
                line="",
                content=f"{len(ext_links)} external link(s)",
                why="The workbook links to another file; the budget must not depend on another file.",
                fix="Replace external links with values or move the data into this workbook.",
            )
        )

    for sheet_name in wb_formulas.sheetnames:
        ws = wb_formulas[sheet_name]
        matches = []
        for row in range(1, ws.max_row + 1):
            for col in range(1, ws.max_column + 1):
                formula = cell_formula(ws.cell(row=row, column=col))
                if formula is None:
                    continue
                cleaned = re.sub(r'"(?:[^"]|"")*"', " ", formula)
                if EXTERNAL_REF_RE.search(cleaned) is not None:
                    coord = f"{get_column_letter(col)}{row}"
                    code_val, line_name = row_context(ws, sheet_name, row)
                    matches.append((coord, formula, code_val, line_name))
        if matches:
            shown = [coord for coord, unused_f, unused_c, unused_l in matches[:5]]
            extra = len(matches) - len(shown)
            cell_list = ", ".join(shown)
            summary = f"{cell_list} (+{extra} more)" if extra > 0 else cell_list
            first_coord, first_formula, first_code, first_line = matches[0]
            findings.append(
                make_finding(
                    check="consistency",
                    severity="high",
                    sheet=sheet_name,
                    cell=cell_list,
                    code=first_code if len(matches) == 1 else None,
                    line=first_line if len(matches) == 1 else "",
                    content=first_formula,
                    why=(
                        f"Formula(s) in {summary} reference another workbook; "
                        "the budget must not depend on another file."
                    ),
                    fix="Replace with values or move the data into this workbook.",
                )
            )
    return findings


def check_consistency(wb_formulas, wb_values) -> list[dict]:
    """Run internal consistency checks across department tabs and Consolidated."""
    findings = []
    findings.extend(check_external_links(wb_formulas))
    cached_missing = has_missing_cached_values(wb_formulas, wb_values)
    if cached_missing:
        findings.append(
            make_finding(
                check="consistency",
                severity="review",
                sheet=CONSOLIDATED,
                cell="",
                code=None,
                line="",
                content="",
                why=(
                    "Cached values are missing; open the file in Excel, "
                    "let it calculate, save, and run again."
                ),
                fix="Open the workbook in Excel, allow formulas to calculate, save, and re-run.",
            )
        )

    coa_codes = collect_coa_codes(wb_formulas, wb_values)
    if coa_codes is None:
        findings.append(
            make_finding(
                check="consistency",
                severity="review",
                sheet=COA_SHEET,
                cell="",
                code=None,
                line="",
                content="",
                why="The Chart of Accounts tab is missing, so account codes could not be verified.",
                fix="Restore the 'Chart of Accounts - Accounts' tab from the template.",
            )
        )

    target_sheets = [
        name
        for name in wb_formulas.sheetnames
        if is_dept_tab(name) or name == CONSOLIDATED
    ]
    cons_by_code = {}
    dept_by_code = {}
    missing_coa_by_code = {}

    for sheet_name in target_sheets:
        ws_form = wb_formulas[sheet_name]
        ws_val = wb_values[sheet_name]
        first_row_of_code = {}

        for row in range(4, ws_form.max_row + 1):
            code_val = as_int(ws_form.cell(row=row, column=2).value)
            line_name = str(ws_form.cell(row=row, column=3).value or "").strip()

            # Text-dash check in D..P (cols 4..16) on all rows >= 4.
            for col in range(4, 17):
                f_cell = ws_form.cell(row=row, column=col)
                v_val = ws_val.cell(row=row, column=col).value
                dash_text = None
                if (
                    cell_formula(f_cell) is None
                    and isinstance(f_cell.value, str)
                    and f_cell.value.strip() in TEXT_DASHES
                ):
                    dash_text = f_cell.value.strip()
                elif not cached_missing and isinstance(v_val, str) and v_val.strip() in TEXT_DASHES:
                    dash_text = v_val.strip()
                if dash_text is not None:
                    findings.append(
                        make_finding(
                            check="consistency",
                            severity="high",
                            sheet=sheet_name,
                            cell=f"{get_column_letter(col)}{row}",
                            code=code_val,
                            line=line_name,
                            content=dash_text,
                            why=(
                                "A dash typed as text is not a number; "
                                "totals treat it as zero or error."
                            ),
                            fix="Replace the text dash with 0 or a formula.",
                        )
                    )

            if code_val is None:
                continue

            # A code repeated on one department tab is counted twice by Consolidated's SUMIF.
            if sheet_name != CONSOLIDATED:
                if code_val in first_row_of_code:
                    findings.append(
                        make_finding(
                            check="consistency",
                            severity="high",
                            sheet=sheet_name,
                            cell=f"B{row}",
                            code=code_val,
                            line=line_name,
                            content=str(code_val),
                            why=(
                                f"Code {code_val} is already on row {first_row_of_code[code_val]} "
                                f"of {sheet_name}; Consolidated's SUMIF counts both rows."
                            ),
                            fix="Merge the two rows into one line or give one of them its own code.",
                        )
                    )
                else:
                    first_row_of_code[code_val] = row

            # Chart of Accounts code check (grouped once per missing code).
            if coa_codes is not None and code_val not in coa_codes:
                missing_coa_by_code.setdefault(code_val, []).append(
                    (sheet_name, f"B{row}", line_name)
                )

            if cached_missing:
                continue

            d_val = ws_val.cell(row=row, column=4).value
            q_val = ws_val.cell(row=row, column=17).value
            ep_vals = [ws_val.cell(row=row, column=col).value for col in range(5, 17)]

            if is_number(q_val):
                ep_sum = sum(float(v) for v in ep_vals if is_number(v))
                if abs(float(q_val) - ep_sum) > MONEY_TOLERANCE:
                    findings.append(
                        make_finding(
                            check="consistency",
                            severity="high",
                            sheet=sheet_name,
                            cell=f"Q{row}",
                            code=code_val,
                            line=line_name,
                            content=f"{float(q_val):,.2f}",
                            why=(
                                f"Annual Budget (Q{row} = {float(q_val):,.2f}) does not match "
                                f"the sum of months Jun-May ({ep_sum:,.2f})."
                            ),
                            fix=f"Set Q{row} to =SUM(E{row}:P{row}) and verify the monthly values.",
                        )
                    )

            if is_number(d_val) and is_number(q_val):
                if abs(float(d_val) - float(q_val)) > MONEY_TOLERANCE:
                    findings.append(
                        make_finding(
                            check="consistency",
                            severity="high",
                            sheet=sheet_name,
                            cell=f"D{row}",
                            code=code_val,
                            line=line_name,
                            content=f"{float(d_val):,.2f}",
                            why=(
                                f"Annual Target (D{row} = {float(d_val):,.2f}) does not match "
                                f"Annual Budget (Q{row} = {float(q_val):,.2f})."
                            ),
                            fix="Reconcile Annual Target with the sum of the 12 monthly budgets.",
                        )
                    )

            # Keep every tie-out column's value so Consolidated can be compared column by column.
            col_vals = {col: ws_val.cell(row=row, column=col).value for col in TIE_OUT_COLUMNS}
            if sheet_name == CONSOLIDATED:
                cons_by_code[code_val] = (row, line_name, col_vals)
            else:
                dept_by_code.setdefault(code_val, []).append((sheet_name, row, line_name, col_vals))

    for code_val, occurrences in missing_coa_by_code.items():
        first_sheet, first_cell, first_line = occurrences[0]
        tabs = list(dict.fromkeys(s for s, unused_c, unused_l in occurrences))
        findings.append(
            make_finding(
                check="consistency",
                severity="high",
                sheet=first_sheet,
                cell=first_cell,
                code=code_val,
                line=first_line,
                content=str(code_val),
                why=f"Code {code_val} is on {', '.join(tabs)} but not in the Chart of Accounts tab.",
                fix="Use a valid Chart of Accounts code or update the COA tab.",
            )
        )

    if not cached_missing and CONSOLIDATED in wb_values.sheetnames:
        for code_val, (c_row, c_line, c_vals) in cons_by_code.items():
            dept_entries = dept_by_code.get(code_val, [])
            # Non-numbers (blank, text) count as zero on both sides.
            mismatches = []
            for col in TIE_OUT_COLUMNS:
                dept_sum = sum(
                    float(vals[col]) for unused_s, unused_r, unused_l, vals in dept_entries
                    if is_number(vals[col])
                )
                c_num = float(c_vals[col]) if is_number(c_vals[col]) else 0.0
                if abs(c_num - dept_sum) > MONEY_TOLERANCE:
                    mismatches.append((col, c_num, dept_sum))
            if mismatches:
                first_col, c_num, dept_sum = mismatches[0]
                first_letter = get_column_letter(first_col)
                col_name = "Annual Target" if first_col == 4 else f"column {first_letter}"
                why = (
                    f"Consolidated {col_name} ({c_num:,.2f}) does not match the sum "
                    f"of department tabs ({dept_sum:,.2f}) for code {code_val}."
                )
                if len(mismatches) > 1:
                    others = ", ".join(
                        f"{get_column_letter(col)} (Consolidated {c:,.2f} vs departments {d:,.2f})"
                        for col, c, d in mismatches[1:]
                    )
                    why += f" Also different in: {others}."
                fix = (
                    f"Update Consolidated {first_letter}{c_row} to sum column {first_letter} "
                    "across all department tabs"
                )
                fix += ", and check the other columns listed." if len(mismatches) > 1 else "."
                findings.append(
                    make_finding(
                        check="consistency",
                        severity="high",
                        sheet=CONSOLIDATED,
                        cell=f"{first_letter}{c_row}",
                        code=code_val,
                        line=c_line,
                        content=format_value(c_vals[first_col]),
                        why=why,
                        fix=fix,
                    )
                )

        for code_val, entries in dept_by_code.items():
            if code_val not in cons_by_code:
                for sheet_name, d_row, d_line, d_vals in entries:
                    findings.append(
                        make_finding(
                            check="consistency",
                            severity="high",
                            sheet=sheet_name,
                            cell=f"D{d_row}",
                            code=code_val,
                            line=d_line,
                            content=format_value(d_vals[4]),
                            why=f"Code {code_val} exists on {sheet_name} but is missing from Consolidated.",
                            fix=f"Add account code {code_val} to Consolidated so it is included in totals.",
                        )
                    )

    return findings


# (3.5): Rule 5 - Totals rows, side-table sums, and sheet protection.
def normalize_label(value) -> str:
    """Upper-case a column B label and collapse spacing so label matching ignores case."""
    if not isinstance(value, str):
        return ""
    # split() with no argument breaks on any run of whitespace, so join() re-spaces cleanly.
    return " ".join(value.upper().split())


def normalize_formula(formula: str) -> str:
    """Drop the leading '=', every '$' and every space, and upper-case, so formulas compare."""
    text = formula.replace("$", "").replace(" ", "").upper()
    return text[1:] if text.startswith("=") else text


def cached_number(ws_val, row: int, col: int) -> float:
    """Return a cell's saved value as a float, counting blanks and text as zero."""
    value = ws_val.cell(row=row, column=col).value
    return float(value) if is_number(value) else 0.0


def list_cells(coords: list[str]) -> str:
    """Show the first few cell references and how many more there are."""
    shown = ", ".join(coords[:MAX_LISTED_CELLS])
    extra = len(coords) - MAX_LISTED_CELLS
    return f"{shown} (+{extra} more)" if extra > 0 else shown


def totals_finding(sheet, cell, line, severity, content, why, fix, code=None) -> dict:
    """Build a finding for the totals check (code is None on TOTAL/NET rows)."""
    return make_finding(
        check="totals",
        severity=severity,
        sheet=sheet,
        cell=cell,
        code=code,
        line=line,
        content=content,
        why=why,
        fix=fix,
    )


def find_total_layout(ws_form) -> dict:
    """Locate TOTAL/NET label rows, coded line rows, and each TOTAL's block of lines."""
    label_rows = {}
    coded_rows = []
    for row in range(4, ws_form.max_row + 1):
        raw = ws_form.cell(row=row, column=2).value
        if as_int(raw) is not None:
            coded_rows.append(row)
            continue
        label = normalize_label(raw)
        # Header rows also have text in column B; only the known TOTAL/NET labels count.
        is_known = label in SIMPLE_TOTAL_LABELS or label in COMPOSITE_ROWS
        if is_known and label not in label_rows:
            label_rows[label] = row

    # The checked area ends at the last NET row (or the last TOTAL row if there is no NET row).
    net_rows = [row for label, row in label_rows.items() if label.startswith("NET ")]
    if net_rows:
        last_row = max(net_rows)
    else:
        last_row = max(label_rows.values()) if label_rows else None

    # A simple TOTAL's block = the unbroken run of coded rows directly above it.
    coded_set = set(coded_rows)
    blocks = {}
    for label in SIMPLE_TOTAL_LABELS:
        if label not in label_rows:
            continue
        total_row = label_rows[label]
        first = total_row
        while first - 1 in coded_set:
            first -= 1
        if first < total_row:
            blocks[label] = (first, total_row - 1)

    line_rows = [row for row in coded_rows if last_row is not None and row <= last_row]
    return {
        "label_rows": label_rows,
        "blocks": blocks,
        "line_rows": line_rows,
        "coded_count": len(coded_rows),
        "last_row": last_row,
    }


def expected_total(label: str, layout: dict, ws_val, col: int) -> dict | None:
    """Return the recomputed value and accepted formulas for one TOTAL/NET cell, or None."""
    rows = layout["label_rows"]
    row = rows[label]
    letter = get_column_letter(col)
    if label in layout["blocks"]:
        first, last = layout["blocks"][label]
        value = sum(cached_number(ws_val, r, col) for r in range(first, last + 1))
        preferred = f"SUM({letter}{first}:{letter}{last})"
        meaning = f"rows {first} to {last} add up to"
    elif label in COMPOSITE_ROWS:
        op, label_a, label_b = COMPOSITE_ROWS[label]
        if label_a not in rows or label_b not in rows:
            return None
        row_a, row_b = rows[label_a], rows[label_b]
        # Compare with what the two rows show now, so one wrong total is reported only once.
        value_a = cached_number(ws_val, row_a, col)
        value_b = cached_number(ws_val, row_b, col)
        value = value_a + value_b if op == "+" else value_a - value_b
        preferred = f"{letter}{row_a}{op}{letter}{row_b}"
        word = "plus" if op == "+" else "minus"
        meaning = f"row {row_a} {word} row {row_b} comes to"
    else:
        return None
    accepted = {preferred}
    # The Annual Budget column may add its own row across the months instead.
    if col == ANNUAL_BUDGET_COL:
        accepted.add(f"SUM(E{row}:P{row})")
    return {"value": value, "accepted": accepted, "preferred": preferred, "meaning": meaning}


def tab_values_missing(ws_form, ws_val, last_row: int | None) -> bool:
    """Return True if the tab has formulas in D..S but none of them has a saved value."""
    end_row = last_row if last_row is not None else ws_form.max_row
    formula_count = 0
    for form_row in ws_form.iter_rows(min_row=4, max_row=end_row, min_col=4, max_col=19):
        for cell in form_row:
            if cell_formula(cell) is None:
                continue
            formula_count += 1
            if ws_val.cell(row=cell.row, column=cell.column).value is not None:
                return False
    return formula_count > 0


def check_total_cell(ws_form, ws_val, sheet_name, line, row, col, spec, values_ok) -> dict | None:
    """Check one TOTAL/NET cell in D..S and return at most one finding for it."""
    f_cell = ws_form.cell(row=row, column=col)
    coord = f"{get_column_letter(col)}{row}"
    expected = spec["value"]
    preferred = spec["preferred"]
    formula = cell_formula(f_cell)
    value = f_cell.value

    if formula is not None:
        if normalize_formula(formula) not in spec["accepted"]:
            return totals_finding(
                sheet_name, coord, line, "high", formula,
                f"{coord} should be ={preferred}; its formula is different, so a line or "
                "total may be left out or the wrong rows used.",
                f"Set {coord} to ={preferred}.",
            )
        saved = ws_val.cell(row=row, column=col).value
        if not values_ok or saved is None:
            return None
        if not is_number(saved):
            return totals_finding(
                sheet_name, coord, line, "high", formula,
                f"{coord} shows '{saved}' instead of a number.",
                "Fix the error in the lines this total uses, then recalculate in Excel.",
            )
        if abs(float(saved) - expected) > MONEY_TOLERANCE:
            return totals_finding(
                sheet_name, coord, line, "high", formula,
                f"{coord} shows {float(saved):,.2f}, but {spec['meaning']} {expected:,.2f}.",
                "Recalculate in Excel (Ctrl+Alt+F9) and save; if it still differs, "
                f"set {coord} to ={preferred}.",
            )
        return None

    if is_number(value):
        if not values_ok:
            return totals_finding(
                sheet_name, coord, line, "review", format_value(value),
                f"{coord} is a typed number, not a formula, so it will not update when the "
                "lines change. Saved values are missing, so it could not be compared.",
                f"Replace it with the formula ={preferred}.",
            )
        if abs(float(value) - expected) > MONEY_TOLERANCE:
            return totals_finding(
                sheet_name, coord, line, "high", format_value(value),
                f"{coord} is a typed number ({float(value):,.2f}), but {spec['meaning']} "
                f"{expected:,.2f}.",
                f"Replace it with the formula ={preferred}.",
            )
        return totals_finding(
            sheet_name, coord, line, "review", format_value(value),
            f"{coord} is a typed number ({float(value):,.2f}). It matches today, but it "
            "won't update when lines change.",
            f"Replace it with the formula ={preferred}.",
        )

    if is_empty_value(value):
        if values_ok and abs(expected) > MONEY_TOLERANCE:
            return totals_finding(
                sheet_name, coord, line, "high", "",
                f"{coord} is empty, but {spec['meaning']} {expected:,.2f}.",
                f"Enter the formula ={preferred}.",
            )
        return None

    return totals_finding(
        sheet_name, coord, line, "high", format_value(value),
        f"{coord} holds the text '{format_value(value)}' instead of a number, so the "
        "totals that use it treat it as zero or show an error.",
        f"Replace it with the formula ={preferred}.",
    )


def check_total_rows(ws_form, ws_val, sheet_name: str, layout: dict, values_ok: bool) -> list[dict]:
    """Check every TOTAL/NET row in D..S, plus coded lines left out of every TOTAL block."""
    findings = []
    for label, row in layout["label_rows"].items():
        line = format_value(ws_form.cell(row=row, column=2).value).strip()
        # Whether the row's parts exist does not depend on the column, so test column D once.
        if expected_total(label, layout, ws_val, TOTAL_COLUMNS[0]) is None:
            continue
        for col in TOTAL_COLUMNS:
            spec = expected_total(label, layout, ws_val, col)
            finding = check_total_cell(
                ws_form, ws_val, sheet_name, line, row, col, spec, values_ok
            )
            if finding is not None:
                findings.append(finding)

    # Every coded line must sit inside one TOTAL block, or it is left out of the totals.
    in_block = set()
    for first, last in layout["blocks"].values():
        in_block.update(range(first, last + 1))
    for row in layout["line_rows"]:
        if row in in_block:
            continue
        code_val, line_name = row_context(ws_form, sheet_name, row)
        findings.append(
            totals_finding(
                sheet_name, f"B{row}", line_name, "high", str(code_val),
                f"Row {row} is not inside any TOTAL block, so it is left out of the totals.",
                "Move the line into a block directly above its TOTAL row (no blank or label "
                "rows in between), or add it to the total formula.",
                code=code_val,
            )
        )

    # One review per tab when the layout does not look like the template.
    labels = layout["label_rows"]
    parts_missing = any(
        label_a not in labels or label_b not in labels
        for label, (unused_op, label_a, label_b) in COMPOSITE_ROWS.items()
        if label in labels
    )
    no_totals = not labels and layout["coded_count"] >= 5
    if parts_missing or no_totals:
        findings.append(
            totals_finding(
                sheet_name, "", "", "review", "",
                "Some TOTAL or NET rows could not be found by their label in column B, so "
                "the totals on this tab were not fully checked. Was the layout changed?",
                "Check that the TOTAL and NET rows still carry their standard labels in column B.",
            )
        )
    return findings


def check_side_tables(ws_form, ws_val, sheet_name: str, first_row: int, values_ok: bool) -> list[dict]:
    """Check column SUMs from first_row down: parallel totals must add the same rows."""
    findings = []
    by_row = {}
    for form_row in ws_form.iter_rows(min_row=first_row, max_row=ws_form.max_row):
        for cell in form_row:
            formula = cell_formula(cell)
            if formula is None:
                continue
            letter = get_column_letter(cell.column)
            for match in COLUMN_SUM_RE.finditer(formula):
                col_a, start, col_b, end = match.groups()
                start, end = int(start), int(end)
                # Only vertical sums in the cell's own column that sit above the cell count.
                if col_a.upper() == letter and col_b.upper() == letter and start <= end < cell.row:
                    by_row.setdefault(cell.row, []).append((cell, (start, end), formula))

    # Parallel totals: the same row's sums should all add the same rows.
    for row, entries in by_row.items():
        counts = Counter(bounds for unused_cell, bounds, unused_f in entries).most_common(2)
        common_bounds, common_count = counts[0]
        # Skip ties and one-off sums: without a clear majority we cannot say which is wrong.
        if common_count < 2 or (len(counts) > 1 and counts[1][1] == common_count):
            continue
        reported = set()
        for cell, bounds, formula in entries:
            if bounds == common_bounds or cell.coordinate in reported:
                continue
            reported.add(cell.coordinate)
            letter = get_column_letter(cell.column)
            findings.append(
                totals_finding(
                    sheet_name, cell.coordinate, "", "high", formula,
                    f"The other totals in row {row} add rows {common_bounds[0]} to "
                    f"{common_bounds[1]}, but {cell.coordinate} adds rows {bounds[0]} to {bounds[1]}.",
                    f"Change {cell.coordinate} to =SUM({letter}{common_bounds[0]}:"
                    f"{letter}{common_bounds[1]}) if the same rows should be included.",
                )
            )

    # Value rule: a plain =SUM(range) must show the sum of the values in that range.
    if values_ok:
        for form_row in ws_form.iter_rows(min_row=first_row, max_row=ws_form.max_row):
            for cell in form_row:
                formula = cell_formula(cell)
                if formula is None:
                    continue
                match = WHOLE_SUM_RE.fullmatch(normalize_formula(formula))
                saved = ws_val.cell(row=cell.row, column=cell.column).value
                if match is None or not is_number(saved):
                    continue
                col_a, row_a, col_b, row_b = match.groups()
                total = 0.0
                for val_row in ws_val.iter_rows(
                    min_row=int(row_a), max_row=min(int(row_b), ws_val.max_row),
                    min_col=column_index_from_string(col_a),
                    max_col=min(column_index_from_string(col_b), ws_val.max_column),
                ):
                    total += sum(float(c.value) for c in val_row if is_number(c.value))
                if abs(float(saved) - total) > MONEY_TOLERANCE:
                    findings.append(
                        totals_finding(
                            sheet_name, cell.coordinate, "", "high", formula,
                            f"{cell.coordinate} shows {float(saved):,.2f}, but the cells it "
                            f"adds up come to {total:,.2f}.",
                            "Recalculate in Excel (Ctrl+Alt+F9) and save; if it still differs, "
                            "check the formula's range.",
                        )
                    )
    return findings


def check_protection(ws_form, sheet_name: str, layout: dict) -> list[dict]:
    """Check that department tabs and Consolidated are protected and their formulas locked."""
    findings = []
    protected = bool(ws_form.protection.sheet)
    if not protected:
        findings.append(
            totals_finding(
                sheet_name, "", "", "review", "",
                "This tab is not protected, so formulas and totals can be typed over by accident.",
                (
                    "In Excel choose Review > Protect Sheet; every cell on Consolidated stays locked."
                    if sheet_name == CONSOLIDATED
                    else "In Excel choose Review > Protect Sheet after locking the totals, the "
                    "Annual Budget column and the account codes and names."
                ),
            )
        )

    unlocked = []
    if sheet_name == CONSOLIDATED:
        # Consolidated is all formulas: none of them should be editable, protected or not.
        for sheet_row in ws_form.iter_rows():
            for cell in sheet_row:
                if cell_formula(cell) is not None and cell.protection.locked is False:
                    unlocked.append(cell.coordinate)
        what = "formula cells on Consolidated"
    elif protected:
        # On department tabs only totals, Annual Budget, codes and names must stay locked;
        # months, targets, prior-year columns and notes are editable by design.
        total_rows = set(layout["label_rows"].values())
        line_rows = set(layout["line_rows"])
        for row in sorted(total_rows | line_rows):
            cols = set()
            if row in total_rows:
                cols.update(TOTAL_COLUMNS)
            if row in line_rows:
                cols.update((2, 3, ANNUAL_BUDGET_COL))
            for col in sorted(cols):
                if ws_form.cell(row=row, column=col).protection.locked is False:
                    unlocked.append(f"{get_column_letter(col)}{row}")
        what = "total, Annual Budget, account code or line name cells"
    if unlocked:
        findings.append(
            totals_finding(
                sheet_name, list_cells(unlocked), "", "review", "",
                f"{len(unlocked)} {what} are unlocked, so anyone can type over them "
                "without Excel warning them.",
                "Select those cells, open Format Cells > Protection, tick Locked, and "
                "protect the sheet again.",
            )
        )
    return findings


def check_totals(wb_formulas, wb_values) -> list[dict]:
    """Check TOTAL/NET rows, side-table sums on supporting tabs, and sheet protection."""
    findings = []
    global_missing = has_missing_cached_values(wb_formulas, wb_values)
    for sheet_name in wb_formulas.sheetnames:
        ws_form = wb_formulas[sheet_name]
        ws_val = wb_values[sheet_name]
        if is_dept_tab(sheet_name) or sheet_name == CONSOLIDATED:
            layout = find_total_layout(ws_form)
            values_ok = not (
                global_missing or tab_values_missing(ws_form, ws_val, layout["last_row"])
            )
            findings.extend(check_total_rows(ws_form, ws_val, sheet_name, layout, values_ok))
            # Department tabs also carry side tables below the last NET row.
            if is_dept_tab(sheet_name) and layout["last_row"] is not None:
                findings.extend(
                    check_side_tables(
                        ws_form, ws_val, sheet_name, layout["last_row"] + 1, not global_missing
                    )
                )
            findings.extend(check_protection(ws_form, sheet_name, layout))
        elif sheet_name in DRIVER_TAB_SET:
            findings.extend(
                check_side_tables(ws_form, ws_val, sheet_name, 1, not global_missing)
            )
    return findings


# (3.6): Rule 6 - Required annual budget lines on Consolidated.
def check_required_lines(wb_formulas, wb_values) -> list[dict]:
    """Verify every required expense line exists on Consolidated with non-zero budget."""
    if CONSOLIDATED not in wb_values.sheetnames:
        return [
            make_finding(
                check="required_lines",
                severity="high",
                sheet=CONSOLIDATED,
                cell="",
                code=None,
                line="",
                content="",
                why="The Consolidated tab is missing, so required budget lines could not be verified.",
                fix="Restore the Consolidated tab in the budget master workbook.",
            )
        ]

    ws_val = wb_values[CONSOLIDATED]
    ws_form = wb_formulas[CONSOLIDATED]
    code_rows = {}
    for row in range(4, ws_val.max_row + 1):
        code_val = as_int(ws_val.cell(row=row, column=2).value)
        if code_val is not None and code_val not in code_rows:
            code_rows[code_val] = row

    findings = []
    for code, name in REQUIRED_LINES.items():
        if code not in code_rows:
            findings.append(
                make_finding(
                    check="required_lines",
                    severity="high",
                    sheet=CONSOLIDATED,
                    cell="",
                    code=code,
                    line=name,
                    content="",
                    why=f"No budget line for {name} ({code}).",
                    fix="Add this line to the appropriate department tab(s) and Consolidated, and budget it.",
                )
            )
        else:
            row = code_rows[code]
            d_val = ws_val.cell(row=row, column=4).value
            if d_val is None or (is_number(d_val) and d_val == 0):
                line_label = str(ws_val.cell(row=row, column=3).value or name).strip()
                findings.append(
                    make_finding(
                        check="required_lines",
                        severity="high",
                        sheet=CONSOLIDATED,
                        cell=f"D{row}",
                        code=code,
                        line=line_label,
                        content=format_cell(ws_form.cell(row=row, column=4)),
                        why=f"The {name} line ({code}) has no budget.",
                        fix="Budget this cost; it must be paid every year.",
                    )
                )

    return findings


##############################################
##  (4): Runner, Markdown report, and CLI.  ##
##############################################
# (4.1): Main entry point running all rules and sorting findings.
def finding_sort_key(
    finding: dict,
    sheet_order: dict[str, int],
) -> tuple[int, int, int, int, int]:
    """Sort key: high before review, sheet workbook order, row, then column."""
    severity_rank = 0 if finding["severity"] == "high" else 1
    sheet_rank = sheet_order.get(finding["sheet"], len(sheet_order))
    if finding["cell"]:
        coord_match = re.match(r"\$?([A-Za-z]{1,3})\$?(\d+)", finding["cell"].strip())
        if coord_match:
            row, col = coordinate_to_tuple(f"{coord_match.group(1)}{coord_match.group(2)}")
        else:
            row, col = (0, 0)
    else:
        row, col = (0, 0)
    check_rank = CHECK_ORDER.index(finding["check"])
    return (severity_rank, sheet_rank, row, col, check_rank)


def run_checks(path) -> list[dict]:
    """Load the workbook twice (formulas + cached values), run all rules, and sort."""
    if hasattr(path, "seek"):
        path.seek(0)
    wb_formulas = openpyxl.load_workbook(path, data_only=False)
    if hasattr(path, "seek"):
        path.seek(0)
    wb_values = openpyxl.load_workbook(path, data_only=True)

    try:
        sheet_order = {name: idx for idx, name in enumerate(wb_formulas.sheetnames)}
        findings = []
        findings.extend(check_parameters(wb_formulas, wb_values))
        findings.extend(check_rolled_forward(wb_formulas, wb_values))
        findings.extend(check_hard_coded(wb_formulas, wb_values))
        findings.extend(check_consistency(wb_formulas, wb_values))
        findings.extend(check_totals(wb_formulas, wb_values))
        findings.extend(check_required_lines(wb_formulas, wb_values))
        findings.sort(key=lambda item: finding_sort_key(item, sheet_order))
        return findings
    finally:
        wb_formulas.close()
        wb_values.close()


# (4.2): Markdown report rendering helpers.
def escape_md_cell(text: str) -> str:
    """Escape pipe characters and collapse newlines for Markdown table cells."""
    single_line = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return single_line.replace("|", "\\|")


def format_md_code(content: str) -> str:
    """Wrap formula/value text in Markdown backticks after escaping pipes and newlines."""
    if content == "":
        return ""
    escaped = escape_md_cell(content)
    if "`" in escaped:
        return f"`` {escaped} ``"
    return f"`{escaped}`"


def section_explainer(check_name: str, driver_tabs: list[str]) -> str:
    """Return a plain-English 2-3 sentence explainer for each check section."""
    if check_name == "parameters":
        return (
            "This section checks the Parameters table on the Assumptions tab, where "
            "each parameter has one row per validity period. High-severity statuses "
            "flag missing sources (No source), periods that end before FY end or start "
            "mid-year without an adjacent row (Lapses before FY end, Starts mid-year), "
            "and CPI-indexed values that diverge from the CPI-inflated previous period; "
            "review statuses flag unconfirmed Estimates, CPI rows without a prior "
            "period, and unused active parameters (History rows are ignored). It also "
            "flags budget or driver formulas linking to a parameter outside its valid dates."
        )
    if check_name == "rolled_forward":
        driver_list = ", ".join(driver_tabs) if driver_tabs else "none present"
        return (
            "This section flags department Annual Target formulas (column D) that start "
            "from last year's budget or actuals instead of being built from current-year "
            "drivers. Items marked high also apply a hard-coded multiplier rather than "
            "linking to an Assumptions rate. Driver tabs present in this workbook where "
            f"real calculations live: {driver_list}."
        )
    if check_name == "hard_coded":
        return (
            "This section identifies hard-coded numbers inside formulas, typed numbers "
            "sitting between formulas in the same row, and typed values that match an "
            "existing Assumptions parameter. Hard-coded numbers break automatic updates "
            "when rates or headcounts change. Replace typed constants with links to "
            "Assumptions or a supporting driver tab."
        )
    if check_name == "consistency":
        return (
            "This section checks internal arithmetic and coding integrity: whether "
            "Annual Budget equals the sum of the 12 months, whether Annual Target matches "
            "Annual Budget, whether department totals tie out to Consolidated, whether "
            "account codes appear in the Chart of Accounts, whether text dashes sit in "
            "numeric cells, and whether the workbook links to other workbooks. Fix "
            "high-severity mismatches before finalizing the budget."
        )
    if check_name == "totals":
        return (
            "This section checks the TOTAL and NET rows on each department tab and on "
            "Consolidated: each total should add exactly the lines above it, and each net "
            "row should combine the right totals, as formulas rather than typed numbers. "
            "It also checks the sums in the tables below the nets and on the supporting "
            "tabs, and that department tabs and Consolidated are protected with their "
            "formulas locked."
        )
    return (
        "This section verifies that mandatory annual organizational expenses (such as "
        "statutory payroll deductions, audit fees, occupancy, insurance, and bank fees) "
        "exist on the Consolidated tab with a non-zero budget. Missing or zero lines "
        "indicate required costs that still need to be budgeted."
    )


def render_markdown(
    findings: list[dict],
    filename: str,
    generated_at: str,
    driver_tabs: list[str] | None = None,
) -> str:
    """Render findings into a structured Markdown report."""
    active_drivers = DRIVER_TABS if driver_tabs is None else driver_tabs
    lines = [
        "# Budget Integrity Check",
        "",
        f"**File:** {escape_md_cell(filename)}  ",
        f"**Generated:** {escape_md_cell(generated_at)}",
        "",
        (
            "This report checks the construction integrity of the budget workbook itself "
            "(formulas, hard-coded inputs, parameter validity, and internal consistency), "
            "rather than budget-vs-actuals variance. Items marked **high** are likely "
            "errors or unlinked hard-coded values that should be fixed; items marked "
            "**review** should be checked and confirmed."
        ),
        "",
        "## Summary",
        "",
        "| Check | High | Review |",
        "| --- | ---: | ---: |",
    ]

    grouped = {check: [] for check in CHECK_ORDER}
    for item in findings:
        grouped[item["check"]].append(item)

    for check in CHECK_ORDER:
        check_items = grouped[check]
        high_count = sum(1 for item in check_items if item["severity"] == "high")
        review_count = sum(1 for item in check_items if item["severity"] == "review")
        lines.append(f"| {CHECK_TITLES[check]} | {high_count} | {review_count} |")

    for check in CHECK_ORDER:
        lines.extend(
            [
                "",
                f"## {CHECK_TITLES[check]}",
                "",
                section_explainer(check, active_drivers),
                "",
            ]
        )
        check_items = grouped[check]
        if not check_items:
            lines.append("No findings.")
            continue

        lines.extend(
            [
                "| Severity | Cell | Code | Line | Formula / value | Why | Fix |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for item in check_items:
            cell_ref = f"{item['sheet']}!{item['cell']}" if item["cell"] else item["sheet"]
            code_str = str(item["code"]) if item["code"] is not None else ""
            row_cells = [
                item["severity"],
                escape_md_cell(cell_ref),
                code_str,
                escape_md_cell(item["line"]),
                format_md_code(item["content"]),
                escape_md_cell(item["why"]),
                escape_md_cell(item["fix"]),
            ]
            lines.append(f"| {' | '.join(row_cells)} |")

    return "\n".join(lines) + "\n"


# (4.3): Command-line interface.
def main() -> None:
    """Parse CLI arguments, run checks, and write or print the Markdown report."""
    parser = argparse.ArgumentParser(
        description="Run Budget Integrity Checks on a GSS budget master workbook."
    )
    parser.add_argument("xlsx", help="Path to the budget master .xlsx workbook.")
    parser.add_argument(
        "-o",
        "--output",
        help="Optional path to write the Markdown report (prints to stdout if omitted).",
    )
    args = parser.parse_args()

    xlsx_path = Path(args.xlsx)
    findings = run_checks(xlsx_path)

    wb_names = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        present_drivers = [name for name in DRIVER_TABS if name in wb_names.sheetnames]
    finally:
        wb_names.close()

    generated_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    report = render_markdown(
        findings,
        xlsx_path.name,
        generated_at,
        driver_tabs=present_drivers,
    )

    if args.output:
        out_path = Path(args.output)
        out_path.write_text(report, encoding="utf-8")
        high_count = sum(1 for item in findings if item["severity"] == "high")
        review_count = sum(1 for item in findings if item["severity"] == "review")
        print(
            f"Wrote {out_path}: {high_count} high, {review_count} review "
            f"({len(findings)} total)."
        )
    else:
        print(report, end="")


if __name__ == "__main__":
    main()
