import hashlib
import re
from pathlib import Path

import pandas as pd
import requests
import streamlit as st

import engine
import market

st.set_page_config(page_title="FinSight AI", page_icon="📊", layout="wide")
st.title("📊 FinSight AI")
st.subheader("Should you invest in this company? Upload its statements and find out.")
st.write("FinSight reads a company's Profit & Loss, Balance Sheet and Cash Flow, checks how healthy the business is, "
         "compares its share price with competitors, and gives a clear call: **Invest, Wait for a better price, or Avoid**. "
         "An AI analyst then explains the reasoning in plain English and you can download a research note.")
c1, c2, c3, c4, c5 = st.columns(5)
c1.markdown("**1. Upload**  \nPDF of the 3 statements")
c2.markdown("**2. Check**  \nCorrect any figure it misread")
c3.markdown("**3. Market data**  \nPrice, competitors, market mood")
c4.markdown("**4. Decision**  \nHealth, price, competitor check")
c5.markdown("**5. AI note**  \nExplanation and Word report")
with st.expander("How it decides, and what it cannot do"):
    st.markdown("""
| Part | Done by | Why |
|---|---|---|
| Reading the figures | Python, checked by you | Every number shows its source page |
| Ratios, valuation and the decision | Python rules | Same input always gives the same answer, and you can verify it |
| Explanation, risks and Q&A | AI (Gemini) | AI explains the result but does not change it |

**Decision rules (assumptions, not industry standards):** health score 70 or more and price within 10% of peer-based fair value means Invest. 
Score 45 to 70 needs the price to be 15% below fair value. Below 45 means Avoid.

**Limits:** text PDFs only (no scans). Banks get their own scorecard, which does not include gross NPA % or capital adequacy. Not for NBFCs or insurers, and Yahoo Finance data can be wrong or blocked. This is a college project, not investment advice.

**Another company?** Remove the file with the × and upload a new PDF. Everything resets.
""")



@st.cache_data(show_spinner="Reading the PDF…", max_entries=10)
def read(pdf_bytes):
    """Return (figures, notes, is it a bank, unit printed in the PDF)."""
    pages = engine.read_pages(pdf_bytes)
    bank = engine.is_bank(pages)
    figures, notes = engine.extract_bank(pages) if bank else engine.extract(pages)
    return figures, notes, bank, engine.detect_unit(pages)


def secret(name, default=None):
    try:
        return st.secrets.get(name, default)
    except Exception:  # no secrets file when running locally
        return default


def ask_ai(task, company, lines):
    prompt = ("You are a cautious equity analyst writing for a college project. Use ONLY the facts below. "
              "Never calculate new numbers or invent facts about the company. Plain English, no jargon.\n"
              f"Task: {task}\nCompany: {company}\nFACTS:\n" + "\n".join(lines))
    return gemini(prompt)


@st.cache_data(show_spinner=False, ttl=86400, max_entries=200)
def peer_reply(prompt):
    """Temperature 0 and a one-day cache, so the same company keeps the same competitors."""
    return gemini(prompt, temperature=0)


def gemini(prompt, temperature=None):
    model = secret("GEMINI_MODEL", "gemini-3.5-flash-lite")
    response = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": secret("GEMINI_API_KEY")},
        json={"contents": [{"parts": [{"text": prompt}]}],
              **({} if temperature is None else {"generationConfig": {"temperature": temperature}})}, timeout=40)
    response.raise_for_status()
    parts = response.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts)


def ai_error(error):
    response = getattr(error, "response", None)
    if response is None:
        st.error(f"AI unavailable ({type(error).__name__}). Check your internet and try again.")
        return
    try:
        message = response.json()["error"]["message"]
    except Exception:
        message = "No details given."
    st.error(f"AI unavailable. Error {response.status_code}: {message}")


st.header("1. Upload")
upload = st.file_uploader("PDF with Profit & Loss, Balance Sheet and Cash Flow (text PDF, not a scan)", type="pdf")
# example files kept with the app: (file, company name, financial year, ticker)
EXAMPLES = {"Bank of India (FY2025-26)": ("demo_bank_of_india.pdf", "Bank of India", "FY2025-26", "BANKINDIA.NS"),
            "Sample company (made up)": ("sample_statements.pdf", "Sample Company", "Latest year", "")}
if upload:
    st.session_state.pop("example", None)  # your own file always wins
else:
    st.write("No file yet? Try an example:")
    for column, label in zip(st.columns(len(EXAMPLES) + 2), EXAMPLES):
        if column.button(label, use_container_width=True):
            st.session_state["example"] = label
    if "example" not in st.session_state:
        st.stop()
    file_name, example_name, example_year, example_ticker = EXAMPLES[st.session_state["example"]]
    st.success(f"Using the example: **{st.session_state['example']}**."
               + (f" Its ticker is **{example_ticker}**, type it in step 3." if example_ticker else "")
               + " Upload your own PDF above to replace it.")
    with open(Path(__file__).parent / file_name, "rb") as example_file:
        example_bytes = example_file.read()

pdf_bytes = upload.getvalue() if upload else example_bytes
file_id = hashlib.md5(pdf_bytes).hexdigest()[:10]
try:
    figures, notes, bank, pdf_unit = read(pdf_bytes)
except Exception as error:
    st.error(f"Could not read this PDF: {error}")
    st.stop()
for note in notes:
    st.warning(note)

if not upload:  # fill in the example's name and year once; the user can still change them
    st.session_state.setdefault(f"co{file_id}", example_name)
    st.session_state.setdefault(f"fy{file_id}", example_year)
c1, c2, c3 = st.columns(3)
company = c1.text_input("Company name", key=f"co{file_id}") or "Company"
year = c2.text_input("Financial year", placeholder="FY2025-26", key=f"fy{file_id}") or "Latest year"
items = engine.BANK_ITEMS if bank else engine.ITEMS
units = {"crore": 1e7, "lakh": 1e5, "million": 1e6, "thousand": 1e3}
unit = c3.selectbox("Figures in the PDF are in ₹", list(units), index=list(units).index(pdf_unit or "crore"), key=f"unit{file_id}",
                    help="Filled in from the PDF when it is printed there. Check it, because the share price comparison depends on it.")

st.header("2. Check the figures")
st.caption(f"Found {len(figures)} of {len(items)}. Compare with your PDF and fix or fill anything. Blank means missing, never zero.")
base = pd.DataFrame([{
    "key": key, "Statement": statement, "Item": label,
    "Current": figures.get(key, {}).get("current"), "Previous": figures.get(key, {}).get("previous"),
    "Status": figures.get(key, {}).get("status", "Not found"),
    "Page": str(figures.get(key, {}).get("page", "")), "Source line": figures.get(key, {}).get("line", ""),
} for key, (label, statement, _) in items.items()]).set_index("key")
base[["Current", "Previous"]] = base[["Current", "Previous"]].astype(float)
edited = st.data_editor(base, hide_index=True, key=f"table{file_id}", height=840,
                        disabled=["Statement", "Item", "Status", "Page", "Source line"])


def column(name):
    return {k: (None if pd.isna(v) else float(v)) for k, v in edited[name].items()}


current, previous = column("Current"), column("Previous")
sources = {}
for key, row in base.iterrows():
    changed = any(column(c)[key] != (None if pd.isna(row[c]) else row[c]) for c in ("Current", "Previous"))
    if changed:
        sources[key] = "Entered by user"
    elif row["Status"] != "Not found":
        sources[key] = f"{row['Status']}, page {row['Page']}"

confirmed = st.checkbox("I have checked these figures against the PDF", key=f"ok{file_id}")
if not confirmed:
    st.stop()


# a new file means a new company, so clear market data typed or fetched for the last one
if st.session_state.get("file_id") != file_id:
    for key in ("ticker", "price", "shares", "vix", "mkt", "market_msg", "peers", "peer_editor", "peer_tickers", "peer_msg",
                "commentary", "answer", "ai_for", "loaded_ticker"):
        st.session_state.pop(key, None)
    st.session_state["file_id"] = file_id

st.header("3. Market data")
st.caption("Optional, but without it the app can only say the company is financially healthy, not whether the price is right.")
PEER_COLUMNS = ["Ticker", "Name", "Price (₹)", "P/E", "P/B", "ROE %", "Net margin %", "Debt/Equity",
                "Revenue growth %", "Profit growth %", "Current ratio"]
if bank:
    PEER_COLUMNS = ["Ticker", "Name", "Price (₹)", "P/E", "P/B", "ROE %", "ROA %", "Profit growth %"]
NUM_COLUMNS = PEER_COLUMNS[2:]


def fetch_market():
    """Button callback: fill price, shares and market signals from Yahoo Finance. Never stops the app."""
    ticker = st.session_state.get("ticker", "").strip().upper()
    if not ticker:
        st.session_state["market_msg"] = ("error", "Type a ticker first, for example RELIANCE.NS")
        return
    data = market.stock(ticker)
    if not data.get("price"):
        st.session_state["market_msg"] = ("error", "Could not fetch it. Check the spelling (NSE tickers end in .NS). Companies that recently split or renamed need their new ticker: "
                                          "Tata Motors is now TMPV.NS (passenger vehicles) and TMCV.NS (commercial vehicles). Yahoo may also be blocking requests, so you can type the values below.")
        return
    st.session_state["price"] = round(data["price"], 2)
    if data.get("shares_crore"):
        st.session_state["shares"] = round(data["shares_crore"], 2)
    st.session_state["mkt"] = {k: data[k] for k in ("hi52", "lo52", "ret1y", "dma200", "beta", "yahoo_eps") if data.get(k) is not None}
    vix, nifty = market.index("^INDIAVIX"), market.index("^NSEI")
    if vix.get("price"):
        st.session_state["vix"] = round(vix["price"], 2)
    if nifty.get("price") and nifty.get("dma200"):
        st.session_state["mkt"]["nifty_gap"] = (nifty["price"] / nifty["dma200"] - 1) * 100
    switched = st.session_state.get("loaded_ticker") not in (None, ticker)
    if switched:  # the old competitors belong to another company
        for key in ("peers", "peer_editor", "peer_msg"):
            st.session_state.pop(key, None)
        st.session_state["peer_tickers"] = ""
    st.session_state["loaded_ticker"] = ticker
    if "peers" not in st.session_state and not st.session_state.get("peer_tickers") and secret("GEMINI_API_KEY"):
        suggest_peers()
    note = "" if data.get("shares_crore") else " Shares outstanding were not available, so type them in."
    st.session_state["market_msg"] = ("success", f"Loaded {ticker} ({data.get('name') or 'name not available'}) from Yahoo Finance. Make sure this is the same company as your statements, and check the price against a second source.{note}")


def store_peers(rows):
    frame = pd.DataFrame(rows, columns=PEER_COLUMNS)
    frame[NUM_COLUMNS] = frame[NUM_COLUMNS].astype(float)
    st.session_state["peers"] = frame
    st.session_state.pop("peer_editor", None)  # old edits no longer match the new table
    return frame


def fetch_peers():
    names = [t.strip().upper() for t in st.session_state.get("peer_tickers", "").split(",") if t.strip()][:8]
    rows = [market.peer(t) for t in names]
    frame = store_peers(rows)
    found = int(frame["P/E"].notna().sum())
    st.session_state["peer_msg"] = ("success" if found else "error",
                                    f"Got P/E for {found} of {len(rows)} companies. Fix or add rows by hand if needed (Screener.in is a good source).")


def ticker_changed():
    """Typing a ticker and pressing Enter loads everything, so no button is needed."""
    if st.session_state.get("ticker", "").strip():
        fetch_market()


def suggest_peers():
    """Ask the AI for NSE competitors in each main line of business, then keep only those Yahoo Finance recognises."""
    ticker = st.session_state.get("ticker", "").strip().upper()
    name = st.session_state.get(f"co{st.session_state.get('file_id')}", "").strip()
    if not (ticker or name):
        st.session_state["peer_msg"] = ("error", "Type the company name at the top or its ticker first, so the AI knows whose competitors to find.")
        return
    if not secret("GEMINI_API_KEY"):
        st.session_state["peer_msg"] = ("error", "AI is off, so type competitor tickers yourself.")
        return
    profile = market.profile(ticker) if ticker else {}
    subject = name or profile.get("name") or ticker
    about = "\n".join(f"{label}: {profile[key]}" for label, key in (("Yahoo industry label", "industry"), ("Business description", "summary")) if profile.get(key))
    try:
        reply = peer_reply(f"Find listed competitors on India's NSE for {subject}.\n{about}\n"
                       "First list its main lines of business: only those that bring a large share of group profit or value, at most 4. "
                       "The industry label may cover only one of them. Most companies have just one.\n"
                       "Then write one line per business, exactly like this: Business name: TICKER1.NS, TICKER2.NS\n"
                       "If there is one business, give its 8 closest competitors. If there are several, give the 4 closest for each. Closest first. "
                       "A competitor must mainly do that business and be of meaningful size. Choose by business only, never by valuation. "
                       + ("This is a bank: treat banking as its one business, and list only banks of the same ownership type (public sector or private) and similar size. " if bank else "") +
                       "Use current Yahoo Finance tickers. Do not list the company itself or its subsidiaries. No other text.")
    except Exception:
        st.session_state["peer_msg"] = ("error", "The AI could not suggest competitors right now. Type them yourself.")
        return
    groups = engine.parse_peer_groups(reply, ticker)
    keep = 5 if len(groups) == 1 else 2  # same number per business, so no single one dominates the median
    rows, lines, skipped = [], [], []
    for business, tickers in groups:
        kept = []
        for candidate in tickers[:8]:
            if len(kept) == keep:
                break
            rec = market.peer(candidate)
            (kept if engine.usable_peer(rec) else skipped).append(rec)
        rows += kept
        if kept:
            lines.append(f"- **{business}:** " + ", ".join(r["Ticker"] + (f" ({r['Industry']})" if r.get("Industry") else "") for r in kept))
    if not rows:
        st.session_state["peer_msg"] = ("error", "Yahoo did not return any competitor data, so it may be busy. Wait a minute and click Suggest competitors, or type the figures yourself.")
        return
    store_peers(rows)
    st.session_state["peer_tickers"] = ", ".join(r["Ticker"] for r in rows)
    left_out = ("\n\nSkipped because Yahoo gave no data, or they make a loss or have negative net worth: "
                + ", ".join(r["Ticker"] for r in skipped) + ".") if skipped else ""
    blend = ("\n\nThis company has several businesses, so the fair price uses the middle P/E across all of them. "
             "It does not know how big each business is, so treat it as a rough guide.") if len(lines) > 1 else ""
    st.session_state["peer_msg"] = ("success", "Competitors picked automatically by line of business:\n\n" + "\n".join(lines) + left_out + blend + "\n\nThe AI can be wrong. Yahoo's industry is shown in brackets, so delete any that do not fit (select the row and press Delete).")


t1, t2 = st.columns([3, 1])
t1.text_input("Ticker (auto-fills price, shares and market signals)", key="ticker", placeholder="INFY.NS or MARUTI.NS", on_change=ticker_changed,
              help="Press Enter and the price, market signals and competitors load by themselves.")
t2.button("Fetch price", on_click=fetch_market, use_container_width=True)
if "market_msg" in st.session_state:
    getattr(st, st.session_state["market_msg"][0])(st.session_state["market_msg"][1])
m1, m2, m3 = st.columns(3)
price = m1.number_input("Share price (₹)", min_value=0.0, value=None, key="price")
shares = m2.number_input("Shares outstanding (crore)", min_value=0.0, value=None, key="shares")
vix = m3.number_input("India VIX (optional)", min_value=0.0, value=None, key="vix", help="The market's fear gauge. Auto-filled by Fetch price.")
with st.expander("What is India VIX?"):
    st.markdown("""
India VIX shows how much the market expects the **Nifty 50 to swing over the next 30 days**. It is worked out from Nifty option prices. Think of it as a fear gauge: when investors are nervous they pay more for protection, and VIX rises.

| VIX | Reading (rule of thumb) |
|---|---|
| Up to 20 | Calm to normal market |
| 20 to 25 | Nervous, bigger price swings |
| Above 25 | High fear, sharp swings |

A high VIX does **not** mean a company is bad. It means prices may swing a lot, so you could buy in parts instead of all at once. It does not change the decision here.
""")

st.subheader("Competitors")
st.caption("Filled in automatically when you enter a ticker: the AI picks competitors for each main line of business. **Suggest competitors** runs it again.")
p1, p2, p3 = st.columns([3, 1, 1])
p1.text_input("Competitor tickers, comma separated (up to 8)", key="peer_tickers", placeholder="MARUTI.NS, EICHERMOT.NS, ASHOKLEY.NS")
p2.button("Suggest competitors", on_click=suggest_peers, use_container_width=True)
p3.button("Fetch these tickers", on_click=fetch_peers, use_container_width=True)
if "peer_msg" in st.session_state:
    getattr(st, st.session_state["peer_msg"][0])(st.session_state["peer_msg"][1])
empty = pd.DataFrame({c: pd.Series(dtype=str if c in ("Ticker", "Name") else float) for c in PEER_COLUMNS})
peers = st.data_editor(st.session_state.get("peers", empty), num_rows="dynamic", hide_index=True, key="peer_editor", use_container_width=True,
                       column_config={c: st.column_config.NumberColumn(format="%.2f" if c == "Price (₹)" else "%.1f") for c in NUM_COLUMNS})
peer_pe, peer_pb = engine.median(peers["P/E"]), engine.median(peers["P/B"])
if peer_pe:
    st.caption(f"Competitor median P/E {peer_pe:.1f}" + (f", P/B {peer_pb:.1f}" if peer_pb else "") + ". The median ignores one extreme company.")

if bank:
    ratio_list, checks = engine.bank_ratios(current, previous), engine.bank_integrity(current)
    val = engine.valuation(engine.with_bank_equity(current), previous, units[unit], price, shares, peer_pe, peer_pb, bank=True)
else:
    ratio_list, checks = engine.ratios(current, previous), engine.integrity(current)
    val = engine.valuation(current, previous, units[unit], price, shares, peer_pe, peer_pb)
timing = engine.timing_rows(price, st.session_state.get("mkt"), vix)
decision = engine.decide(ratio_list, checks, val, timing)
extra_rows = engine.valuation_rows(val) + timing
peer_list = [dict(r) for r in peers.dropna(subset=["Ticker"]).to_dict("records")]

if decision["call"] == "AVOID":
    no_price_reason = "No buy price: financial health is too weak to buy at any price by these rules."
elif decision["call"] == "CHECK INPUTS":
    no_price_reason = "No buy price: the market price and fair price are too far apart to trust. Fix the likely cause shown above."
elif decision["call"] == "NO DECISION":
    no_price_reason = "No buy price yet: fix the figures or missing data above first."
else:
    needs = [n for n, v in (("share price", price), ("shares outstanding", shares), ("competitors with a P/E", peer_pe)) if not v]
    no_price_reason = ("Buy at or below shows N/A because you have not entered: " + ", ".join(needs) + "." if needs
                       else "Buy at or below could not be worked out, because the company's profit per share is not positive.")

comparison = None
if peer_list:
    ratio_values = {r["name"]: r["value"] for r in ratio_list}
    main_pe = None if decision["call"] == "CHECK INPUTS" else val.get("pe")  # a mixed-up price would make the company look falsely cheap or dear
    comparison = engine.compare(company, price, main_pe, None if decision["call"] == "CHECK INPUTS" else val.get("pb"), ratio_values, peer_list, bank)
answer_kind, decision["buy"], decision["better"] = engine.buy_answer(decision, price, comparison)

st.header("4. Decision")
getattr(st, answer_kind)(f"**Should you buy at this price?** {decision['buy']}\n\n**Do any competitors look better?** {decision['better']}")
a, b, c, d = st.columns(4)
a.metric("Decision", decision["call"])
b.metric("Health score", "N/A" if decision["score"] is None else f"{decision['score']:.0f}/100")
c.metric("Fair price (peers)", "N/A" if not decision["fair"] else f"₹{decision['fair']:,.0f}")
d.metric("Buy at or below", "N/A" if not decision["target"] else f"₹{decision['target']:,.0f}")
with st.expander("What do 'Fair price (peers)' and 'Buy at or below' mean?", expanded=True):
    basis = ("It is the bank's net worth per share (book value) × the competitors' middle P/B. P/B is how many rupees people pay for each ₹1 of net worth, "
             "and it is the usual way to price banks." if val.get("fair_basis") == "P/B" or bank else
             "It is the company's profit per share (EPS) × the competitors' middle P/E. P/E is how many rupees people pay for each ₹1 of yearly profit.")
    sums = (f"\n\nHere: ₹{val['bvps']:,.1f} × {peer_pb:,.2f} = **₹{val['fair_price']:,.0f}**." if val.get("fair_basis") == "P/B" else f"\n\nHere: ₹{val['eps']:,.1f} × {peer_pe:,.1f} = **₹{val['fair_price']:,.0f}**." if val.get("fair_basis") == "P/E" else "")
    st.markdown("**Fair price (peers)** is what one share would cost if investors valued this company like its competitors. "
                + basis + sums + "\n\n**Buy at or below** is the most you should pay by this app's rules. A strong company (health 70 or more) can cost up to 10% above "
                "the fair price. A moderate one (45 to 70) must be at least 15% below it, as a safety margin.\n\n"
                "It is a rough guide, not a forecast. It ignores faster growth or better quality than competitors. College project, not investment advice.")
warnings = [w for w in (engine.eps_warning(val, st.session_state.get("mkt")),) if w]
decision["warnings"] = warnings
decision["causes"] = engine.mismatch_causes(val, st.session_state.get("mkt")) if decision["call"] == "CHECK INPUTS" else []
if decision["call"] == "CHECK INPUTS":
    st.error(decision["reason"] + "\n\n**Likely cause:**\n\n" + "\n".join(f"- {c}" for c in decision["causes"]))
else:
    st.write(decision["reason"])
    for w in warnings:  # under CHECK INPUTS the causes above already say this
        st.warning(w)
if decision["target"] is None:
    st.caption(no_price_reason)
if decision["note"]:
    st.info(decision["note"])
st.caption(f"Data coverage {decision['coverage']:.0f}%.")
for name, ok, left, right in checks:
    (st.success if ok else st.error)(f"{name}: {left:,.0f} vs {right:,.0f}")

st.subheader("Financial health")
st.dataframe(pd.DataFrame([{"Area": r["group"], "Ratio": r["name"], "Value": engine.fmt(r), "Rating": r["rating"] or "-",
                            "Meaning": r["meaning"], "Formula": r["formula"], "Scoring rule": r["rule"]} for r in ratio_list]),
             hide_index=True, use_container_width=True)
st.subheader("Valuation and market timing")
if extra_rows:
    st.dataframe(pd.DataFrame(extra_rows).drop(columns="Group"), hide_index=True, use_container_width=True)
else:
    st.info("Add the share price and shares outstanding above to see valuation and timing.")

st.header("5. Compare with competitors")
if not peer_list:
    st.info("Add competitors above to see how the company ranks against them.")
else:
    getattr(st, comparison["kind"])(comparison["verdict"])
    if decision["call"] == "CHECK INPUTS":
        st.caption("Your company's P/E is left blank on purpose: the price and fair price did not match, so a P/E from mixed-up inputs "
                   "would make it look falsely cheap or dear. It is ranked on health only until you fix the inputs.")
    st.dataframe(pd.DataFrame(comparison["rows"]), hide_index=True, use_container_width=True,
                 column_config={c: st.column_config.NumberColumn(format="%.1f") for c in ("P/E", "ROE %", "Net margin %", "Debt/Equity", "Health score", "Pick score")}
                 | {c: st.column_config.NumberColumn(format="%.2f") for c in ("P/B", "ROA %")})
    st.caption(f"Health score uses the same thresholds as the main scorecard on {3 if bank else 6} metrics. Value compares {'P/B' if bank else 'P/E'} with the group median "
               "(cheap at 90% or less, expensive above 110%). Pick score = 60% health + 40% value. Your company's figures come from its annual "
               "statements and the competitors' from Yahoo's trailing numbers, so small gaps are noise. Fill any blank cells by hand.")

st.header("6. AI analyst")
facts = [f"Decision (set by fixed rules, do not change it): {decision['call']}. {decision['reason']}"]
facts += ["Should you buy at this price: " + decision["buy"], "Do competitors look better: " + decision["better"]]
if decision["target"] is None:
    facts.append("Buy-at-or-below price: " + no_price_reason)
if decision["target"]:
    facts.append(f"Buy at or below: ₹{decision['target']:,.0f}. Peer-based fair price: ₹{decision['fair']:,.0f}. Current price: ₹{price:,.0f}.")
facts += [f"Health - {r['name']}: {engine.fmt(r)} ({r['rating'] or 'no data'}). {r['meaning']}" for r in ratio_list]
facts += [f"{r['Group']} - {r['Metric']}: {r['Value']} ({r['Reading']}). {r['Meaning']}" for r in extra_rows]
facts += [f"Competitor {p['Name'] or p['Ticker']}: price {p['Price (₹)']}, P/E {p['P/E']}, P/B {p['P/B']}" for p in peer_list]
facts += ["WARNING: " + w for w in warnings]
facts += ["Likely cause of CHECK INPUTS: " + c.replace("**", "") for c in decision["causes"]]
if comparison:
    facts.append("Competitor comparison: " + comparison["verdict"])
    facts += [f"Compared - {r['Company']}: health {r['Health score']}, value {r['Value']}, pick score {r['Pick score']}" for r in comparison["rows"]]
if decision["note"]:
    facts.append(decision["note"])
signature = f"{file_id}|{company}|{facts}"
if st.session_state.get("ai_for") != signature:  # figures or market data changed, so old AI text is stale
    st.session_state.update(ai_for=signature, commentary="", answer="")
if not secret("GEMINI_API_KEY"):
    st.info("AI is off. Add GEMINI_API_KEY in the app's Secrets to switch it on.")
else:
    st.caption("Sends the company name, decision, ratios and your question to Google, not your PDF.")
    task = (f"Write a recommendation note under 250 words. Line 1 must be exactly 'Recommendation: {decision['call']}'. "
            "Then 'Why:' with 3 or 4 bullets quoting the facts (health, price versus competitors, market timing). "
            "Then 'Price to wait for:' giving the buy-at-or-below price if one is given. If not, explain in one plain sentence why, using the fact provided, and what the user should add. "
            "If a competitor comparison is given, say in one bullet whether a competitor looks better and why. "
            "Then 'Risks and what to check next:' with 2 or 3 bullets built from the weak or missing items. "
            "You may suggest what to look for in the annual report notes. Do not change the recommendation.")
    if st.button("Write AI recommendation"):
        try:
            with st.spinner("Writing…"):
                st.session_state["commentary"] = ask_ai(task, company, facts)
        except Exception as error:
            ai_error(error)
    st.write(st.session_state["commentary"])
    with st.form("ask"):
        question = st.text_input("Ask about these results", placeholder="Why wait instead of buying now?")
        if st.form_submit_button("Ask") and question:
            try:
                with st.spinner("Thinking…"):
                    st.session_state["answer"] = ask_ai(f"Answer briefly: {question}", company, facts)
            except Exception as error:
                ai_error(error)
    st.write(st.session_state["answer"])

st.header("7. Research note")
report = engine.build_report(company, year, unit, current, previous, sources, ratio_list, checks, decision, extra_rows, peer_list,
                             st.session_state["commentary"], comparison, bank)
st.download_button("Download research note (Word)", report, file_name="FinSight_research_note.docx")
