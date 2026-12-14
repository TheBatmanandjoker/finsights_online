"""FinSight engine: PDF reading, ratios, verdict and report. No Streamlit here."""
import io
import re

import pdfplumber
from docx import Document

# key: (label, statement, patterns matched at the START of a cleaned line)
ITEMS = {
    "revenue": ("Revenue from operations", "P&L", [r"(total )?revenue from operations", r"net sales", r"(total )?operating revenue"]),
    "other_income": ("Other income", "P&L", [r"other income"]),
    "total_income": ("Total income", "P&L", [r"total (income|revenue)\b(?! from)"]),
    "materials": ("Cost of materials consumed", "P&L", [r"cost of (raw )?materials? ?(and components )?consumed", r"cost of goods sold"]),
    "purchases": ("Purchases of stock-in-trade", "P&L", [r"purchases? of (stock|traded|products? for sale|goods)"]),
    "inv_change": ("Change in inventories", "P&L", [r"changes? in inventor"]),
    "finance_cost": ("Finance costs", "P&L", [r"finance costs?", r"interest expense"]),
    "depreciation": ("Depreciation and amortisation", "P&L", [r"depreciation"]),
    "pbt": ("Profit before tax", "P&L", [r"(profit|\(loss\)|profit/ ?\(loss\)) before tax"]),
    "net_profit": ("Net profit", "P&L", [r"(net )?(profit|profit ?/ ?\(loss\)) for the (year|period)", r"(net )?profit after tax"]),
    "cash": ("Cash and cash equivalents", "Balance Sheet", [r"cash and cash equivalents(?! at)"]),
    "receivables": ("Trade receivables", "Balance Sheet", [r"trade receivables"]),
    "inventory": ("Inventories", "Balance Sheet", [r"inventories"]),
    "current_assets": ("Total current assets", "Balance Sheet", [r"total current assets"]),
    "total_assets": ("Total assets", "Balance Sheet", [r"total assets"]),
    "equity": ("Total equity", "Balance Sheet", [r"total equity\b(?! and)", r"total shareholders.? funds"]),
    "debt_noncurrent": ("Non-current borrowings", "Balance Sheet", [r"(non[- ]current|long[- ]term) borrowings"]),
    "debt_current": ("Current borrowings", "Balance Sheet", [r"(current|short[- ]term) borrowings"]),
    "current_liabilities": ("Total current liabilities", "Balance Sheet", [r"total current liabilities"]),
    "cfo": ("Cash flow from operations", "Cash Flow", [r"net cash (flows? )?(generated |used )?\(?(from|used in)?\)?.{0,20}operating activities", r"cash (flow )?from operating activities"]),
    "cfi": ("Cash flow from investing", "Cash Flow", [r"net cash.{0,35}investing activities", r"cash (flow )?from investing activities"]),
    "cff": ("Cash flow from financing", "Cash Flow", [r"net cash.{0,35}financing activities", r"cash (flow )?from financing activities"]),
    "capex": ("Capital expenditure", "Cash Flow", [r"(purchase|acquisition)s? of (property|fixed|tangible)", r"(payments?|expenditure) (for|on|towards) (purchase of )?(property|fixed|capital)", r"capital expenditure"]),
}

NUMBER = re.compile(r"^\(?-?\d[\d,]*(\.\d+)?\)?$")
DASHES = {"-", "–", "—"}


def to_number(token):
    if token in DASHES:
        return 0.0  # a printed dash means nil in the statement
    negative = token.startswith("(") or token.startswith("-")
    value = float(token.strip("()-").replace(",", ""))
    return -value if negative else value


def split_row(line):
    """Return (label, [numbers]) using the numeric tokens at the end of a line."""
    tokens = line.replace("₹", " ").replace("`", " ").split()
    numbers = []
    while tokens and (NUMBER.match(tokens[-1]) or tokens[-1] in DASHES):
        numbers.insert(0, tokens.pop())
    return " ".join(tokens), numbers


def clean_label(label):
    label = label.lower().strip()
    # drop list markers such as "I.", "(a)", "iv)", "1."
    label = re.sub(r"^(\(?([ivx]{1,5}|[a-h]|\d{1,2})[\).]\s*)+", "", label)
    return re.sub(r"^[ivx]{2,5}\s+", "", label)  # "XV Profit for the year"


def page_texts(page):
    """Text of one PDF page. A wide page is usually two printed pages, so read each half separately."""
    if page.width <= page.height * 1.2:
        return [page.extract_text() or ""]
    middle = page.width / 2
    words = page.extract_words()
    crossing = sum(1 for w in words if w["x0"] < middle - 2 and w["x1"] > middle + 2)
    if crossing > 3:  # a single wide table, so do not cut it
        return [page.extract_text() or ""]
    return [page.crop((0, 0, middle, page.height)).extract_text() or "",
            page.crop((middle, 0, page.width, page.height)).extract_text() or ""]


def read_pages(pdf_bytes, max_pages=40):
    """Return a list of (pdf page number, text) blocks."""
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        if len(pdf.pages) > max_pages:
            raise ValueError(f"This PDF has {len(pdf.pages)} pages. Upload only the three statements (up to {max_pages} pages).")
        blocks = []
        for number, page in enumerate(pdf.pages, 1):
            header = (page.extract_text() or "")[:300].lower()
            if "changes in equity" in header:
                continue  # not one of the three statements, and its rows look like balance sheet rows
            basis = "standalone " if "standalone" in header else "consolidated " if "consolidated" in header else ""
            blocks += [(number, basis, text) for text in page_texts(page)]
        return blocks


def extract(pages):
    """Return (figures, notes). figures[key] = dict(current, previous, page, line, status)."""
    figures, notes = {}, []
    if len("".join(text for _, _, text in pages).strip()) < 100:
        return figures, ["No selectable text found. This looks like a scanned PDF, which is not supported."]

    bases = {basis for _, basis, _ in pages if basis}
    if len(bases) == 2:
        pages = [p for p in pages if p[1] != "standalone "]
        notes.append("Both standalone and consolidated pages found. Only consolidated pages were used.")
    elif bases == {"standalone "}:
        notes.append("These are STANDALONE statements (parent company only). "
                     "For an investment view, upload the consolidated statements.")

    section, equity_parts = None, {}
    block, continuing = None, {}
    for page_no, _, text in pages:
        for line in text.splitlines():
            label, numbers = split_row(line)
            name = clean_label(label)
            # some balance sheets print current totals with no label
            if re.match(r"current (assets|liabilities)\b", name) and not numbers:
                block = "current_" + name.split()[1]
            elif re.match(r"(total (assets|equity|liabilities|current|non)|equity|non[- ]current)", name):
                block = None
            elif block and not label and len(numbers) == 2:
                figures.setdefault(block, dict(current=to_number(numbers[0]), previous=to_number(numbers[1]), page=page_no,
                                               line=line.strip(), status="Reported (unlabelled subtotal)"))
                block = None
            if re.match(r"non[- ]current liabilities", name):
                section = "noncurrent"
            elif re.match(r"current liabilities", name):
                section = "current"
            elif re.match(r"(total current liabilities|total equity and|cash flow)", name):
                section = None
            if len(numbers) < 2:
                continue
            row = dict(current=to_number(numbers[-2]), previous=to_number(numbers[-1]),
                       page=page_no, line=line.strip(), status="Reported")
            if name.startswith("borrowings") and section:
                figures.setdefault(f"debt_{section}", row)
                continue
            for part in ("equity share capital", "other equity", "non-controlling interest", "non controlling interest"):
                if name.startswith(part):
                    equity_parts.setdefault(part.replace("non controlling", "non-controlling"), row)
            for key, (_, _, patterns) in ITEMS.items():
                if any(re.match(p, name) for p in patterns):
                    if key in ("pbt", "net_profit") and "discontinued" in name and "continuing" not in name:
                        notes.append("This company has discontinued operations. Net profit includes them but revenue "
                                     "does not, so margin and profit growth need care.")
                    elif key in ("pbt", "net_profit") and "continuing" in name and "discontinued" not in name:
                        continuing.setdefault(key, row)
                    else:
                        figures.setdefault(key, row)
                    break

    for key, row in continuing.items():
        figures.setdefault(key, row)  # use the continuing figure only when no total is printed
    if not {"cfo", "cfi", "cff"} & figures.keys():
        notes.append("No Cash Flow Statement found. Add those pages to the PDF and upload again.")
    notes = list(dict.fromkeys(notes))

    if "equity" not in figures and {"equity share capital", "other equity"} <= equity_parts.keys():
        rows = list(equity_parts.values())
        figures["equity"] = dict(
            current=sum(r["current"] for r in rows), previous=sum(r["previous"] for r in rows),
            page=rows[0]["page"], line=" + ".join(equity_parts), status="Derived")
    return figures, notes


# Banks use a different statement format (Banking Regulation Act, Forms A and B), so they get their own items.
# key: (label, statement, (blocks of the statement it may come from, pattern searched anywhere in the label))
BANK_ITEMS = {
    "interest_earned": ("Interest earned", "P&L", (("income",), r"interest earned$")),
    "other_income": ("Other income", "P&L", (("income",), r"other income$")),
    "total_income": ("Total income", "P&L", (("income",), r"\btotal$")),
    "interest_expended": ("Interest expended", "P&L", (("expenditure",), r"interest expended$")),
    "opex": ("Operating expenses", "P&L", (("expenditure",), r"operating expenses$")),
    "provisions": ("Provisions and contingencies (includes tax)", "P&L", (("expenditure",), r"provisions (and|&) contingencies$")),
    "total_expenditure": ("Total expenditure", "P&L", (("expenditure",), r"\btotal$")),
    "net_profit": ("Net profit", "P&L", (("profit", "expenditure"), r"net profit(?!.*(before|brought)).*for the (year|period)")),
    "capital": ("Capital", "Balance Sheet", (("liabilities",), r"\bcapital$")),
    "reserves": ("Reserves and surplus", "Balance Sheet", (("liabilities",), r"reserves (and|&) surplus$")),
    "minority": ("Minority interest", "Balance Sheet", (("liabilities",), r"minorit(y|ies) interest$")),
    "deposits": ("Deposits", "Balance Sheet", (("liabilities",), r"\bdeposits$")),
    "borrowings": ("Borrowings", "Balance Sheet", (("liabilities",), r"\bborrowings$")),
    "other_liabilities": ("Other liabilities and provisions", "Balance Sheet", (("liabilities",), r"other liabilities (and|&) provisions$")),
    "cash_rbi": ("Cash and balances with RBI", "Balance Sheet", (("assets",), r"cash and balances? with reserve bank")),
    "bank_balances": ("Balances with banks, money at call", "Balance Sheet", (("assets",), r"balances? with banks")),
    "investments": ("Investments", "Balance Sheet", (("assets",), r"\binvestments$")),
    "advances": ("Advances (loans given)", "Balance Sheet", (("assets",), r"\badvances$")),
    "fixed_assets": ("Fixed assets", "Balance Sheet", (("assets",), r"fixed assets$")),
    "other_assets": ("Other assets", "Balance Sheet", (("assets",), r"other assets$")),
    "total_assets": ("Total assets", "Balance Sheet", (("assets",), r"\btotal$")),
    "pbt": ("Profit before tax", "Cash Flow", (("cash",), r"net profit before tax")),
    "npa_provision": ("Provision for bad loans (NPAs)", "Cash Flow", (("cash",), r"provisions? .{0,25}(npas?\b|non[- ]performing)")),
    "cfo": ("Cash flow from operations", "Cash Flow", (("cash",), r"net cash.{0,35}operating activities")),
    "cfi": ("Cash flow from investing", "Cash Flow", (("cash",), r"net cash.{0,35}investing activities")),
    "cff": ("Cash flow from financing", "Cash Flow", (("cash",), r"net cash.{0,35}financing activities")),
}
BANK_BLOCKS = [("liabilities", r"capital (and|&) liabilities$"), ("assets", r"\bassets$"), ("income", r"\bincome$"),
               ("expenditure", r"\bexpenditure$"), ("profit", r"\bprofit( ?/ ?\(?loss\)?)?$")]


def is_bank(pages):
    text = " ".join(text for _, _, text in pages).lower()
    return all(word in text for word in ("interest earned", "interest expended", "deposits", "advances"))


def detect_unit(pages):
    """Read the unit printed on the statements. None when it is not stated."""
    text = " ".join(text for _, _, text in pages).lower()
    found = {"thousand": len(re.findall(r"000.?s omitted|in thousands?\b|in .?000\b", text)), "crore": len(re.findall(r"in crores?\b", text)),
             "lakh": len(re.findall(r"in lakhs?\b|in lacs?\b", text)), "million": len(re.findall(r"in millions?\b", text))}
    best = max(found, key=found.get)
    return best if found[best] else None


def extract_bank(pages):
    """Like extract(), for banks. Labels are searched anywhere in the line because Hindi text often comes first."""
    figures, block = {}, None
    notes = ["Bank detected. Banks are judged with a bank scorecard (margins, return on assets, costs, capital, bad-loan cost), not the normal company one. "
             "It cannot see gross NPA % or the capital adequacy ratio, so check those in the annual report."]
    bases = {basis for _, basis, _ in pages if basis}
    if len(bases) == 2:
        pages = [p for p in pages if p[1] != "standalone "]
        notes.append("Both standalone and consolidated pages found. Only consolidated pages were used.")
    for page_no, _, text in pages:
        if re.search(r"cash flow", text[:600].lower()):
            block = "cash"
        for line in text.splitlines():
            label, numbers = split_row(line)
            name = label.lower().strip()
            if len(numbers) < 2:
                block = next((b for b, pattern in BANK_BLOCKS if not numbers and block != "cash" and re.search(pattern, name)), block)
                if re.search(r"^(profit and loss account|balance sheet)\b", name):
                    block = None
                elif re.search(r"statement of cash flows?|cash flow statement for", name):
                    block = "cash"
                continue
            for key, (_, _, (blocks, pattern)) in BANK_ITEMS.items():
                if key not in figures and block in blocks and re.search(pattern, name):
                    english = re.search(pattern, name).start()
                    figures[key] = dict(current=to_number(numbers[-2]), previous=to_number(numbers[-1]), page=page_no,
                                        line=(label[english:] + "  " + "  ".join(numbers)).strip(), status="Reported")
                    break
    if not {"cfo", "cfi", "cff"} & figures.keys():
        notes.append("No Cash Flow Statement found. Profit before tax and bad-loan cost will be blank unless you type them in.")
    return figures, notes


def with_bank_equity(cur):
    """Shareholders' money in a bank = capital + reserves."""
    return {**cur, "equity": add(cur.get("capital"), cur.get("reserves"))}


def div(a, b, scale=1.0):
    if a is None or b is None or b == 0:
        return None
    return a / b * scale


def add(*values):
    return None if any(v is None for v in values) else sum(values)


MEANING = {  # strong, moderate, weak
    "Revenue growth": ("Sales are growing well.", "Sales are growing slowly.", "Sales are shrinking."),
    "Profit growth": ("Profit is rising well.", "Profit is rising slowly.", "Profit is falling."),
    "Net profit margin": ("Keeps a healthy share of each rupee of sales.", "Margin is average.", "Very little profit from each rupee of sales."),
    "Return on equity": ("Uses shareholders' money efficiently.", "Returns are okay, not great.", "Poor return on shareholders' money."),
    "Return on assets": ("Assets earn a good profit.", "Assets earn an average profit.", "Assets earn little profit."),
    "Current ratio": ("Can comfortably pay bills due within a year.", "Just enough to pay bills due within a year.", "Bills due within a year exceed short-term assets."),
    "Quick ratio": ("Can pay short-term bills without selling stock.", "Tight unless stock is sold.", "Depends on selling stock to pay bills."),
    "Debt to equity": ("Low borrowing.", "Moderate borrowing.", "Heavily borrowed."),
    "Interest coverage": ("Profit covers interest many times over.", "Interest is covered with limited room.", "Profit barely covers interest."),
    "Cash conversion": ("Profit is turning into real cash.", "Only part of the profit turns into cash.", "Profit is not turning into cash."),
    "Net interest income growth": ("Earnings from lending are growing well.", "Earnings from lending are growing slowly.", "Earnings from lending are shrinking."),
    "Loan growth": ("Lending is growing well.", "Lending is growing slowly.", "Lending is shrinking."),
    "Net interest margin": ("Earns a healthy spread between loans and deposits.", "Earns an average spread on its assets.", "Earns a thin spread on its assets."),
    "Return on assets (bank)": ("Earns a good profit on its assets for a bank.", "Earns an average profit on its assets for a bank.", "Earns little profit on its assets."),
    "Cost to income": ("Runs efficiently.", "Running costs are average.", "Running costs eat up most of its income."),
    "Bad-loan cost": ("Sets aside little for bad loans.", "Sets aside a moderate amount for bad loans.", "Sets aside a lot for bad loans."),
    "Equity to assets": ("Has a solid cushion of its own money.", "Has a moderate cushion of its own money.", "Has a thin cushion against losses."),
    "Loans to deposits": ("Deposits comfortably fund its loans.", "Deposits fund its loans with limited room.", "Lends out nearly all its deposits or more."),
    "Free cash flow margin": ("Plenty of cash left after investing.", "Little cash left after investing.", "Spending is higher than cash earned."),
}


def ratios(cur, prev):
    """cur / prev are {key: number or None}. Returns list of ratio dicts."""
    g = cur.get
    debt = add(g("debt_current"), g("debt_noncurrent"))
    quick_assets = None if add(g("current_assets"), g("inventory")) is None else g("current_assets") - g("inventory")
    capex = None if g("capex") is None else abs(g("capex"))
    finance = None if g("finance_cost") is None else abs(g("finance_cost"))
    equity = g("equity") if (g("equity") or 0) > 0 else None  # ratios on negative equity mislead

    def growth(key):
        old = prev.get(key)
        if g(key) is None or old is None or old <= 0:
            return None
        return (g(key) - old) / old * 100

    # name, group, value, unit, formula, good, weak, higher_is_better, weight
    table = [
        ("Revenue growth", "Growth", growth("revenue"), "%", "(Revenue - last year) / last year", 10, 0, True, 10),
        ("Profit growth", "Growth", growth("net_profit"), "%", "(Net profit - last year) / last year", 10, 0, True, 10),
        ("Net profit margin", "Profitability", div(g("net_profit"), g("revenue"), 100), "%", "Net profit / Revenue", 10, 5, True, 10),
        ("Return on equity", "Profitability", div(g("net_profit"), equity, 100), "%", "Net profit / Total equity", 15, 8, True, 15),
        ("Return on assets", "Profitability", div(g("net_profit"), g("total_assets"), 100), "%", "Net profit / Total assets", 7, 3, True, 5),
        ("Current ratio", "Liquidity", div(g("current_assets"), g("current_liabilities")), "x", "Current assets / Current liabilities", 1.5, 1.0, True, 8),
        ("Quick ratio", "Liquidity", div(quick_assets, g("current_liabilities")), "x", "(Current assets - Inventory) / Current liabilities", 1.0, 0.7, True, 5),
        ("Debt to equity", "Solvency", div(debt, equity), "x", "(Current + non-current borrowings) / Equity", 0.5, 1.5, False, 12),
        ("Interest coverage", "Solvency", div(add(g("pbt"), finance), finance), "x", "(PBT + Finance costs) / Finance costs", 5, 2, True, 10),
        ("Cash conversion", "Cash flow", div(g("cfo"), g("net_profit")) if (g("net_profit") or 0) > 0 else None, "x", "Operating cash flow / Net profit", 1.0, 0.7, True, 10),
        ("Free cash flow margin", "Cash flow", div(None if add(g("cfo"), capex) is None else g("cfo") - capex, g("revenue"), 100), "%", "(Operating cash flow - Capex) / Revenue", 8, 0, True, 5),
    ]
    return score_table(table)


def bank_ratios(cur, prev):
    """Scorecard for banks. Same shape as ratios(). Thresholds are assumptions based on common rules of thumb."""
    g, old = with_bank_equity(cur), with_bank_equity(prev)

    def nii(x):
        return None if add(x.get("interest_earned"), x.get("interest_expended")) is None else x["interest_earned"] - x["interest_expended"]

    def growth(now, before):
        return None if now is None or before is None or before <= 0 else (now / before - 1) * 100

    equity = g["equity"] if (g["equity"] or 0) > 0 else None
    table = [
        ("Net interest income growth", "Growth", growth(nii(g), nii(old)), "%", "(Interest earned - interest expended) vs last year", 10, 0, True, 10),
        ("Profit growth", "Growth", growth(g.get("net_profit"), old.get("net_profit")), "%", "(Net profit - last year) / last year", 10, 0, True, 10),
        ("Loan growth", "Growth", growth(g.get("advances"), old.get("advances")), "%", "(Advances - last year) / last year", 10, 0, True, 5),
        ("Net interest margin", "Profitability", div(nii(g), g.get("total_assets"), 100), "%", "(Interest earned - interest expended) / Total assets", 3, 2, True, 15),
        ("Return on assets (bank)", "Profitability", div(g.get("net_profit"), g.get("total_assets"), 100), "%", "Net profit / Total assets", 1, 0.5, True, 15),
        ("Return on equity", "Profitability", div(g.get("net_profit"), equity, 100), "%", "Net profit / (Capital + reserves)", 15, 8, True, 15),
        ("Cost to income", "Efficiency", div(g.get("opex"), add(nii(g), g.get("other_income")), 100), "%", "Operating expenses / (Net interest income + other income)", 45, 60, False, 10),
        ("Bad-loan cost", "Asset quality", div(g.get("npa_provision"), g.get("advances"), 100), "%", "Provision for NPAs / Advances", 0.5, 1.5, False, 10),
        ("Equity to assets", "Safety", div(equity, g.get("total_assets"), 100), "%", "(Capital + reserves) / Total assets", 8, 5, True, 10),
        ("Loans to deposits", "Safety", div(g.get("advances"), g.get("deposits"), 100), "%", "Advances / Deposits", 80, 90, False, 5),
    ]
    return score_table(table)


def score_table(table):
    out = []
    for name, group, value, unit, formula, good, weak, higher, weight in table:
        points = rating = None
        if value is not None:
            sign = 1 if higher else -1
            if sign * value >= sign * good:
                points, rating = 1.0, "Strong"
            elif sign * value >= sign * weak:
                points, rating = 0.5, "Moderate"
            else:
                points, rating = 0.0, "Weak"
        out.append(dict(name=name, group=group, value=value, unit=unit, formula=formula,
                        rule=f"Strong {'≥' if higher else '≤'} {good}{unit}, weak {'<' if higher else '>'} {weak}{unit}",
                        points=points, rating=rating, weight=weight,
                        meaning=MEANING[name][int(2 - points * 2)] if points is not None
                        else "Data missing, so this could not be judged."))
    return out


def fmt(r):
    return "Not available" if r["value"] is None else f"{r['value']:.2f}{r['unit']}"


def integrity(cur, tolerance=0.005):
    checks = []

    def check(name, left, right):
        if left is not None and right is not None:
            ok = abs(left - right) <= max(1.0, abs(right) * tolerance)
            checks.append((name, ok, left, right))

    check("Revenue + other income = total income", add(cur.get("revenue"), cur.get("other_income")), cur.get("total_income"))
    if cur.get("current_assets") is not None and cur.get("total_assets") is not None:
        checks.append(("Current assets do not exceed total assets", cur["current_assets"] <= cur["total_assets"], cur["current_assets"], cur["total_assets"]))
    if cur.get("equity") is not None and cur.get("current_liabilities") is not None and cur.get("total_assets") is not None:
        used = cur["equity"] + cur["current_liabilities"]
        checks.append(("Equity + current liabilities do not exceed total assets", used <= cur["total_assets"] * (1 + tolerance), used, cur["total_assets"]))
    return checks


def bank_integrity(cur, tolerance=0.005):
    """Do the printed parts add up to the printed totals? A misread figure shows up here."""
    checks = []
    for name, parts, total in (
            ("Interest earned + other income = total income", ("interest_earned", "other_income"), "total_income"),
            ("Interest + operating expenses + provisions = total expenditure", ("interest_expended", "opex", "provisions"), "total_expenditure"),
            ("Capital + reserves + deposits + borrowings + other liabilities = balance sheet total",
             ("capital", "reserves", "deposits", "borrowings", "other_liabilities"), "total_assets"),
            ("Cash + bank balances + investments + advances + fixed + other assets = balance sheet total",
             ("cash_rbi", "bank_balances", "investments", "advances", "fixed_assets", "other_assets"), "total_assets")):
        left, right = add(*(cur.get(p) for p in parts)), cur.get(total)
        if left is not None and right is not None:
            if "capital" in parts:
                left += cur.get("minority") or 0
            checks.append((name, abs(left - right) <= max(1.0, abs(right) * tolerance), left, right))
    return checks


def median(values):
    clean = sorted(float(v) for v in values if v is not None and v == v and v > 0)
    if not clean:
        return None
    mid = len(clean) // 2
    return clean[mid] if len(clean) % 2 else (clean[mid - 1] + clean[mid]) / 2


def valuation(cur, prev, unit_value, price=None, shares_crore=None, peer_pe=None, peer_pb=None, bank=False):
    """Price-based numbers. Empty dict when price or shares are missing."""
    if not price or not shares_crore:
        return {}
    out = dict(price=price, peer_pe=peer_pe, peer_pb=peer_pb)
    profit, old = cur.get("net_profit"), prev.get("net_profit")
    if profit is not None:
        out["eps"] = profit * unit_value / (shares_crore * 1e7)
        if out["eps"] > 0:
            out["pe"] = price / out["eps"]
    if (cur.get("equity") or 0) > 0:
        out["bvps"] = cur["equity"] * unit_value / (shares_crore * 1e7)
        out["pb"] = price / out["bvps"]
    if "pe" in out and profit and old and old > 0 and profit > old:
        out["peg"] = out["pe"] / ((profit / old - 1) * 100)
    if peer_pe and "pe" in out:
        out["pe_vs_peers"] = (out["pe"] / peer_pe - 1) * 100
        out["fair_price"], out["fair_basis"] = peer_pe * out["eps"], "P/E"
    if peer_pb and "pb" in out:
        out["pb_vs_peers"] = (out["pb"] / peer_pb - 1) * 100
        if "fair_price" not in out:
            out["fair_price"], out["fair_basis"] = peer_pb * out["bvps"], "P/B"
    if bank and "pb_vs_peers" in out:  # banks are normally valued on book value
        out["fair_price"], out["fair_basis"] = peer_pb * out["bvps"], "P/B"
    if "fair_price" in out:
        out["upside"] = (out["fair_price"] / price - 1) * 100
    return out


def row(group, metric, value, reading, meaning):
    return dict(Group=group, Metric=metric, Value=value, Reading=reading, Meaning=meaning)


def band(x, low, high):
    return "Supports" if x < low else "Caution" if x > high else "Neutral"


def valuation_rows(val):
    rows = []
    if "eps" in val:
        rows.append(row("Valuation", "EPS (₹)", f"{val['eps']:.2f}", "-", "Profit per share. It must be positive to work out a P/E."))
    for key, label, peer_key, what in (("pe", "P/E", "peer_pe", "yearly profit"), ("pb", "P/B", "peer_pb", "book value")):
        if key not in val:
            continue
        rel = val.get(f"{key}_vs_peers")
        if rel is None:
            reading, meaning = "-", f"You pay {val[key]:.1f} times {what}. Add competitors to compare."
        else:
            reading = band(rel, -10, 10)
            meaning = f"{abs(rel):.0f}% {'below' if rel < 0 else 'above'} the competitor median of {val[peer_key]:.1f}."
        rows.append(row("Valuation", label, f"{val[key]:.2f}", reading, meaning))
    if "peg" in val:
        rows.append(row("Valuation", "PEG", f"{val['peg']:.2f}", "Supports" if val["peg"] < 1 else "Caution" if val["peg"] > 2 else "Neutral",
                        "P/E divided by profit growth %. Below 1 is cheap for the growth, above 2 is expensive."))
    if "fair_price" in val:
        rows.append(row("Valuation", "Fair price (peer based)", f"₹{val['fair_price']:,.0f}", band(-val["upside"], -10, 10),
                        f"Price if it traded at the competitor median {val['fair_basis']}: {val['upside']:+.0f}% from ₹{val['price']:,.0f}. A rough guide, not a forecast."))
    return rows


def timing_rows(price, mkt, vix=None):
    """Market and price-trend signals. Only rows with data are returned."""
    mkt = mkt or {}
    rows = []
    hi, lo = mkt.get("hi52"), mkt.get("lo52")
    if price and hi and lo and hi > lo:
        pos = min(max((price - lo) / (hi - lo) * 100, 0), 100)
        rows.append(row("Timing", "Position in 52-week range", f"{pos:.0f}%", "Supports" if pos < 25 else "Caution" if pos > 85 else "Neutral",
                        "Near the yearly low: may be cheap, or the market sees a problem." if pos < 25 else
                        "Near the yearly high: less room for error." if pos > 85 else "Middle of its yearly range."))
    if mkt.get("ret1y") is not None:
        r = mkt["ret1y"]
        rows.append(row("Timing", "1-year price return", f"{r:+.0f}%", "Caution" if r > 40 else "Neutral",
                        "Big run-up, so good news may already be in the price." if r > 40 else
                        "Sharp fall. Find out why before buying." if r < -25 else "No extreme move."))
    if price and mkt.get("dma200"):
        gap = (price / mkt["dma200"] - 1) * 100
        rows.append(row("Timing", "Price vs 200-day average", f"{gap:+.0f}%", "Supports" if gap >= 0 else "Caution",
                        "Trading above its long-term average: uptrend." if gap >= 0 else "Trading below its long-term average: downtrend."))
    if mkt.get("beta"):
        b = mkt["beta"]
        rows.append(row("Timing", "Beta", f"{b:.2f}", "Caution" if b > 1.3 else "Neutral",
                        "Swings much more than the market." if b > 1.3 else "Swings much less than the market." if b < 0.8 else "Moves roughly with the market."))
    if vix:
        rows.append(row("Market", "India VIX (fear index)", f"{vix:.1f}", "Supports" if vix <= 20 else "Caution",
                        "Calm market." if vix <= 20 else "Nervous market. Prices can swing a lot." if vix <= 25 else "High fear. Expect sharp swings."))
    if mkt.get("nifty_gap") is not None:
        g = mkt["nifty_gap"]
        rows.append(row("Market", "Nifty 50 vs 200-day average", f"{g:+.1f}%", "Supports" if g >= 0 else "Caution",
                        "Overall market is in an uptrend." if g >= 0 else "Overall market is weak."))
    return rows


RULES = {  # metric: (good, weak, higher_is_better, weight). Same numbers as the main scorecard.
    "Revenue growth": (10, 0, True, 10),
    "Profit growth": (10, 0, True, 10),
    "Net profit margin": (10, 5, True, 10),
    "Return on equity": (15, 8, True, 15),
    "Current ratio": (1.5, 1.0, True, 8),
    "Debt to equity": (0.5, 1.5, False, 12),
}
PEER_METRICS = {"Revenue growth": "Revenue growth %", "Profit growth": "Profit growth %", "Net profit margin": "Net margin %",
                "Return on equity": "ROE %", "Current ratio": "Current ratio", "Debt to equity": "Debt/Equity"}


BANK_RULES = {"Profit growth": (10, 0, True, 10), "Return on assets (bank)": (1, 0.5, True, 15), "Return on equity": (15, 8, True, 15)}
BANK_PEER_METRICS = {"Profit growth": "Profit growth %", "Return on assets (bank)": "ROA %", "Return on equity": "ROE %"}


def rate(name, value, rules=RULES):
    if value is None or value != value:
        return None
    good, weak, higher, _ = rules[name]
    sign = 1 if higher else -1
    return 1.0 if sign * value >= sign * good else 0.5 if sign * value >= sign * weak else 0.0


def _entry(name, price, pe, pb, metrics, is_main=False, rules=RULES):
    scored = [(n, rate(n, metrics.get(n), rules)) for n in rules]
    scored = [(n, p) for n, p in scored if p is not None]
    weight = sum(rules[n][3] for n, _ in scored)
    coverage = weight / sum(r[3] for r in rules.values()) * 100
    health = sum(rules[n][3] * p for n, p in scored) / weight * 100 if weight and coverage >= 50 else None
    clean = lambda x: None if x is None or x != x or x <= 0 else float(x)
    return dict(name=name, price=price, pe=clean(pe), pb=clean(pb), metrics=metrics, health=health, coverage=coverage, is_main=is_main)


def compare(main_name, main_price, main_pe, main_pb, main_metrics, peer_records, bank=False):
    """Rank the main company and its competitors on health (6 metrics) and price (P/E vs the group).
    Banks use 3 bank metrics and P/B instead."""
    rules, columns, price_key = (BANK_RULES, BANK_PEER_METRICS, "pb") if bank else (RULES, PEER_METRICS, "pe")
    entries = [_entry(f"{main_name} (yours)", main_price, main_pe, main_pb, main_metrics, True, rules)]
    for rec in peer_records:
        entries.append(_entry(rec.get("Name") or rec["Ticker"], rec.get("Price (₹)"), rec.get("P/E"), rec.get("P/B"),
                              {n: rec.get(col) for n, col in columns.items()}, rules=rules))
    pes = [e[price_key] for e in entries if e[price_key]]
    group_pe = median(pes) if len(pes) >= 2 else None
    for e in entries:
        e["value"], e["label"] = None, "-"
        if e[price_key] and group_pe:
            e["value"], e["label"] = ((100, "Cheap") if e[price_key] <= 0.9 * group_pe else (50, "Fair") if e[price_key] <= 1.1 * group_pe else (0, "Expensive"))
        e["pick"] = None if e["health"] is None else (e["health"] if e["value"] is None else 0.6 * e["health"] + 0.4 * e["value"])
    ranked = sorted((e for e in entries if e["pick"] is not None), key=lambda e: -e["pick"])
    main = entries[0]
    if main["pick"] is None:
        verdict, kind = "Not enough data on the main company to rank it.", "info"
    elif len(ranked) < 2:
        verdict, kind = "No competitor had enough data to compare. Fill in the blank cells in the table above.", "info"
    elif ranked[0] is main:
        verdict, kind = f"{main['name']} ranks first of {len(ranked)} on health and price. No competitor looks clearly better.", "success"
    elif ranked[0]["pick"] >= main["pick"] + 10:
        best = ranked[0]
        verdict, kind = (f"{best['name']} looks better than the main company (pick score {best['pick']:.0f} vs {main['pick']:.0f}): "
                         "healthier, cheaper, or both. Research it the same way before deciding.", "warning")
    else:
        best = ranked[0]
        verdict, kind = f"No competitor is clearly better. {best['name']} is slightly ahead ({best['pick']:.0f} vs {main['pick']:.0f}).", "info"
    rows = []
    for e in entries:
        m = e["metrics"]
        rows.append({"Company": e["name"], "Price (₹)": e["price"], "P/E": e["pe"],
                     **({"P/B": e["pb"], "ROE %": m.get("Return on equity"), "ROA %": m.get("Return on assets (bank)")} if bank else
                        {"ROE %": m.get("Return on equity"), "Net margin %": m.get("Net profit margin"), "Debt/Equity": m.get("Debt to equity")}),
                     "Health score": e["health"], "Value": e["label"], "Pick score": e["pick"],
                     "Rank": ranked.index(e) + 1 if e in ranked else None})
    return dict(rows=rows, verdict=verdict, kind=kind, group_pe=group_pe)


def eps_warning(val, mkt):
    """Compare the EPS implied by the statements with the EPS Yahoo reports for the ticker."""
    theirs, ours = (mkt or {}).get("yahoo_eps"), val.get("eps")
    if not theirs or not ours or theirs <= 0 or ours <= 0:
        return None
    ratio = ours / theirs
    if 0.6 <= ratio <= 1.67:
        return None
    return (f"Yahoo reports EPS of ₹{theirs:,.1f} for this ticker, but your statements imply ₹{ours:,.1f}. The ticker may be a different company, "
            "or the statements may be standalone, from another year, or include a discontinued business. Check before relying on the price-based results.")


def parse_peer_groups(reply, own_ticker=""):
    """Read 'Business: A.NS, B.NS' lines into [(business, [tickers])]. Each ticker is used once.
    The order is kept, closest first."""
    groups, seen = [], {own_ticker.upper()}
    for line in reply.splitlines():
        tickers = [t for t in dict.fromkeys(re.findall(r"[A-Z0-9&\-]{1,20}\.NS\b", line.upper())) if t not in seen]
        if not tickers:
            continue
        business = line.split(":")[0].strip(" *-#0123456789.") if ":" in line else ""
        groups.append((business or "Competitors", tickers))
        seen.update(tickers)
    return groups[:4]


def usable_peer(rec):
    """A competitor only helps set a fair price if it makes a profit (P/E above 0) and its net worth is not negative."""
    pe, pb = rec.get("P/E"), rec.get("P/B")
    return bool(rec.get("Name")) and isinstance(pe, (int, float)) and pe > 0 and not (pb is not None and pb < 0)


def mismatch_causes(val, mkt):
    """When price and fair price are far apart, say which input most likely caused it.
    Yahoo's EPS for the ticker separates the two suspects: the statements or the competitors."""
    causes = []
    ours, theirs = val.get("eps"), (mkt or {}).get("yahoo_eps")
    price, peer_pe = val.get("price"), val.get("peer_pe")
    if ours and theirs and ours > 0 and theirs > 0 and not 0.6 <= ours / theirs <= 1.67:
        causes.append(f"**Statements do not match the ticker.** Your statements give a profit per share (EPS) of ₹{ours:,.1f}, "
                      f"but Yahoo reports ₹{theirs:,.1f} for this ticker. The PDF may be standalone instead of consolidated, from another year, "
                      "or for a different company (for example before a demerger), or the share count may be wrong.")
    if val.get("fair_basis") == "P/E" and price and peer_pe and theirs and theirs > 0:
        market_pe = price / theirs
        if not 0.5 <= market_pe / peer_pe <= 2:
            causes.append(f"**Competitors are not comparable.** The market prices this company at about {market_pe:,.1f} times its profit, "
                          f"but the competitors' median is {peer_pe:,.1f}. Investors value it as a different kind of business, "
                          "so these competitors cannot set its fair price. Replace them with companies in the same line of business.")
    if not causes:
        causes.append("Check three things: the ticker is the same company as the statements, the share count is right, "
                      "and the competitors are in the same line of business.")
    return causes


def decide(ratio_list, checks, val, timing=()):
    """Final call from rules, so the same inputs always give the same answer."""
    total = sum(r["weight"] for r in ratio_list)
    have = sum(r["weight"] for r in ratio_list if r["points"] is not None)
    coverage = have / total * 100
    score = None if not have else sum(r["weight"] * r["points"] for r in ratio_list if r["points"] is not None) / have * 100
    out = dict(score=score, coverage=coverage, call="NO DECISION", reason="", target=None, fair=val.get("fair_price"), note="")
    cautions = sum(1 for t in timing if t["Reading"] == "Caution")

    def finish(call, reason, target=None):
        out.update(call=call, reason=reason, target=target)
        if cautions >= 3 and call not in ("NO DECISION", "CHECK INPUTS"):
            out["note"] = f"Market timing shows {cautions} cautions. If you buy, consider doing it in parts."
        return out

    if any(not ok for _, ok, _, _ in checks):
        return finish("NO DECISION", "A statement check failed. Correct the figures first.")
    cash_rows = [r for r in ratio_list if r["group"] == "Cash flow"]  # the bank scorecard has none
    if cash_rows and all(r["points"] is None for r in cash_rows):
        return finish("NO DECISION", "Cash flow figures are missing.")
    if score is None or coverage < 70:
        return finish("NO DECISION", "Less than 70% of the scorecard has data.")
    if score < 45:
        return finish("AVOID", f"Weak financial health ({score:.0f}/100).")
    strong = score >= 70
    price, fair = val.get("price"), val.get("fair_price")
    if not price or not fair:
        if strong:
            return finish("SHORTLIST", f"Strong health ({score:.0f}/100), but the price has not been checked. Add price, shares and competitors.")
        return finish("WAIT", f"Only moderate health ({score:.0f}/100) and the price has not been checked.")
    gap = (price / fair - 1) * 100
    if gap > 100 or gap < -50:  # far more likely to be mixed-up inputs than a real signal
        return finish("CHECK INPUTS", f"The share price (₹{price:,.0f}) and the peer-based fair price (₹{fair:,.0f}) are too far apart to trust, "
                      "so one of the inputs is probably wrong.")
    limit = fair * (1.10 if strong else 0.85)
    if price <= limit:
        return finish("INVEST" if strong else "INVEST (CAUTIOUS)",
                      f"{'Strong' if strong else 'Moderate'} health ({score:.0f}/100) and the price is {gap:+.0f}% versus peer-based fair value.", limit)
    need = "Wait for" if strong else "Moderate health needs a 15% discount to fair value. Wait for"
    return finish("WAIT", f"{'Strong health' if strong else 'Moderate health'} ({score:.0f}/100), but the price is {gap:+.0f}% versus fair value. {need} ₹{limit:,.0f} or lower.", limit)


def buy_answer(decision, price, comparison=None):
    """Plain answers to 'should I buy at this price?' and 'is a competitor better?'. Returns (kind, buy text, competitor text)."""
    call, target = decision["call"], decision["target"]
    if call in ("INVEST", "INVEST (CAUTIOUS)"):
        kind = "success"
        buy = f"Yes, by this app's rules. The price of ₹{price:,.0f} is within the buy limit of ₹{target:,.0f}."
        if call != "INVEST":
            buy += " The company's health is only moderate, so be careful."
    elif call == "AVOID":
        kind, buy = "error", "No. The company's financial health is too weak by this app's rules, whatever the price."
    elif call == "WAIT" and target and price:
        kind = "warning"
        buy = f"Not at this price. It is ₹{price:,.0f} now, and the rules say buy at ₹{target:,.0f} or lower. That is a fall of about {(1 - target / price) * 100:.0f}%."
    else:
        kind, buy = "info", "Cannot say yet. " + decision["reason"]
    if call in ("CHECK INPUTS", "NO DECISION"):
        return kind, buy, "Fix the inputs first, then competitors can be compared fairly."
    rows = (comparison or {}).get("rows", [])
    if len(rows) < 2 or rows[0]["Pick score"] is None:
        return kind, buy, "Not enough competitor data to compare."
    main = rows[0]["Pick score"]
    better = sorted((r for r in rows[1:] if r["Pick score"] is not None and r["Pick score"] >= main + 10), key=lambda r: -r["Pick score"])[:3]
    if not better:
        return kind, buy, "None looks clearly better on health and price together."
    names = ", ".join(f"{r['Company']} ({r['Pick score']:.0f})" for r in better)
    return kind, buy, (f"These score higher on health and price together than this company ({main:.0f}): {names}. "
                       "This is a shortlist, not a buy call. Upload their statements here to check them properly.")


def build_report(company, year, unit, cur, prev, sources, ratio_list, checks, decision, extra_rows, peers, commentary="", comparison=None, bank=False):
    items = BANK_ITEMS if bank else ITEMS
    doc = Document()

    def table(header, rows):
        t = doc.add_table(rows=1, cols=len(header))
        t.style = "Light Grid Accent 1"
        for cell, text in zip(t.rows[0].cells, header):
            cell.text = text
        for r in rows:
            for cell, text in zip(t.add_row().cells, r):
                cell.text = str(text)

    def money(x):
        return "Not available" if x is None or x != x else f"{x:,.2f}"

    score = decision["score"]
    doc.add_heading(f"{company} – Equity Research Note ({year})", 0)
    doc.add_heading("1. Recommendation", 1)
    doc.add_paragraph(f"{decision['call']}. {decision['reason']}")
    if decision.get("buy"):
        doc.add_paragraph("Buy at this price? " + decision["buy"])
        doc.add_paragraph("Do competitors look better? " + decision["better"])
    doc.add_paragraph(f"Financial health score: {'not available' if score is None else f'{score:.0f}/100'}. Data coverage: {decision['coverage']:.0f}%.")
    if decision["fair"]:
        doc.add_paragraph(f"Peer-based fair price: ₹{decision['fair']:,.0f}." + (f" Buy at or below: ₹{decision['target']:,.0f}." if decision["target"] else ""))
    if decision["note"]:
        doc.add_paragraph(decision["note"])
    for cause in decision.get("causes", []):
        doc.add_paragraph("Likely cause: " + cause.replace("**", ""), style="List Bullet")
    for warning in decision.get("warnings", []):
        doc.add_paragraph("Warning: " + warning)
    for title, rating in (("2. Strengths", "Strong"), ("3. Concerns", "Weak")):
        doc.add_heading(title, 1)
        found = [r for r in ratio_list if r["rating"] == rating]
        for r in found:
            doc.add_paragraph(f"{r['name']}: {fmt(r)}. {r['meaning']}", style="List Bullet")
        if not found:
            doc.add_paragraph("None identified by the scorecard.")
    doc.add_heading("4. Financial health ratios", 1)
    table(["Ratio", "Value", "Rating", "Meaning", "Formula"], [[r["name"], fmt(r), r["rating"] or "-", r["meaning"], r["formula"]] for r in ratio_list])
    doc.add_heading("5. Valuation, competitors and market timing", 1)
    if extra_rows:
        table(["Metric", "Value", "Reading", "Meaning"], [[r["Metric"], r["Value"], r["Reading"], r["Meaning"]] for r in extra_rows])
    else:
        doc.add_paragraph("Not assessed: no market data entered.")
    if peers:
        doc.add_paragraph("Competitors used:")
        table(["Company", "Price (₹)", "P/E", "P/B"], [[p["Name"] or p["Ticker"], money(p.get("Price (₹)")), money(p["P/E"]), money(p["P/B"])] for p in peers])
    if comparison:
        doc.add_paragraph("Competitor comparison: " + comparison["verdict"])
        def cell(x):
            return "-" if x is None or x != x else (f"{x:,.1f}" if isinstance(x, float) else str(x))
        table(["Company", "P/E", "Health score", "Value", "Pick score", "Rank"],
              [[r["Company"], cell(r["P/E"]), cell(r["Health score"]), r["Value"], cell(r["Pick score"]), cell(r["Rank"])] for r in comparison["rows"]])
        doc.add_paragraph(f"Pick score = 60% health score + 40% value ({'P/B' if bank else 'P/E'} against the group median). Competitor figures are Yahoo trailing numbers.")
    doc.add_heading(f"6. Financial figures (₹ {unit})", 1)
    table(["Item", "Current", "Previous", "Source"],
          [[items[k][0], money(cur.get(k)), money(prev.get(k)), sources.get(k, "-")] for k in items])
    doc.add_heading("7. Statement checks", 1)
    for name, ok, _, _ in checks:
        doc.add_paragraph(f"{'Passed' if ok else 'FAILED'}: {name}", style="List Bullet")
    if not checks:
        doc.add_paragraph("No checks could be run.")
    if commentary:
        doc.add_heading("8. AI analyst note (review before relying on it)", 1)
        doc.add_paragraph(commentary)
    doc.add_heading("Limitations", 1)
    doc.add_paragraph("The decision comes from fixed rules: health score 70 or more and price within 10% of peer-based fair value gives Invest; "
                      "moderate health needs a 15% discount. These thresholds are assumptions, not industry standards. Competitor P/E and "
                      "market data are from Yahoo Finance or typed by the user and may be wrong. Fair price uses the competitor median and "
                      "ignores growth and quality differences. Banks use a separate scorecard that does not include gross NPA % or capital adequacy. "
                      "Ratios do not suit NBFCs or insurers. Business model, management and "
                      "industry risks are not assessed. This is a college project, not investment advice.")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
