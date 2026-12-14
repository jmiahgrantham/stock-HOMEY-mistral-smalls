import hashlib
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path
from bs4 import BeautifulSoup

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = os.environ.get("BUDDY_MODEL", "mistral-small:latest")
INPUT_DIR = Path("/home/jeremiah/stock_data")
OUTPUT_DIR = Path("/home/jeremiah/stock_reports")
TOP_N = 40
TIMEOUT_SECONDS = 3000
MAX_TEXT_CHARS = 34000

CRITERIA_PROMPT = """
You are a disciplined equity analyst scoring a company from a financial statement snapshot or research file.
First classify the stock as "Tech/Growth", "Dividend/Income", or "Hybrid" using the strict style rules below, then score each of the 4 categories from 0 to 25 (integers).

Style classification rules:
- "Dividend/Income": ONLY use if the stock pays a sustainable dividend yield of 3.0% or higher AND free cash flow comfortably covers the payout. Never use "Dividend/Income" for yields under 3.0% or zero-dividend stocks.
- "Hybrid": Use for profitable companies paying a modest dividend (0.5% to 2.9%) alongside steady earnings growth or buybacks, or mixed cash-return profiles.
- "Tech/Growth": Use for non-dividend or sub-0.5% yield companies driven primarily by revenue/earnings expansion.

Return ONLY valid JSON matching this exact structure:
{
  "company": "Company name",
  "ticker": "Ticker symbol if found",
  "style": "Tech/Growth | Dividend/Income | Hybrid",
  "growth_score": 0,
  "profitability_score": 0,
  "safety_dividend_score": 0,
  "valuation_score": 0,
  "financials_summary": "Concise breakdown of revenue, growth, profitability/margins, cash vs. funded debt, and cash flow / dividend coverage",
  "catalysts": ["Key growth drivers or positive signals"],
  "risks": ["Key red flags, losses, cash burn, dilution, or macro/regulatory risks"],
  "summary": "1-2 sentence bottom-line takeaway for ranking"
}

Scoring rules (0 to 25 per category, 100 total):
- growth_score (0-25): Revenue, EPS, and free cash flow growth trends. Penalize shrinking revenue or negative cash flow growth; reward durable multi-year expansion over one-off spikes.
- profitability_score (0-25): Gross/operating/net margins, ROE/ROIC, and competitive moat. Penalize thin margins or negative shareholder equity.
- safety_dividend_score (0-25): Cash vs. debt, debt-to-equity / leverage, interest coverage, and dividend coverage by free cash flow. Penalize heavy debt loads, high leverage, negative equity, zero dividends when seeking income, or dividends not covered by free cash flow.
- valuation_score (0-25): P/E, P/FCF, Price/Sales, and 52-week range relative to growth, balance-sheet strength, and yield. Penalize expensive multiples on slow growers or heavily indebted companies.
- Balance sheet accuracy: Only cite debt or leverage if funded debt (short-term borrowings, long-term debt, notes/credit lines) or leverage is actually shown in the financial data. Never treat deferred revenue, accounts payable, or operating leases as funded debt or assume debt when none is shown.
"""

PROMPT_HASH = hashlib.sha256(CRITERIA_PROMPT.encode("utf-8")).hexdigest()[:8]

SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "company": {"type": "string"},
        "ticker": {"type": "string"},
        "style": {"type": "string", "enum": ["Tech/Growth", "Dividend/Income", "Hybrid"]},
        "growth_score": {"type": "integer"},
        "profitability_score": {"type": "integer"},
        "safety_dividend_score": {"type": "integer"},
        "valuation_score": {"type": "integer"},
        "financials_summary": {"type": "string"},
        "catalysts": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": [
        "company",
        "ticker",
        "style",
        "growth_score",
        "profitability_score",
        "safety_dividend_score",
        "valuation_score",
        "financials_summary",
        "catalysts",
        "risks",
        "summary",
    ],
}


def extract_pdf_text(pdf_path: Path) -> str:
    res = subprocess.run(
        ["pdftotext", str(pdf_path), "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout.strip()


def extract_html_text(html_path: Path) -> str:
    raw = html_path.read_text(encoding="utf-8", errors="ignore")
    soup = BeautifulSoup(raw, "html.parser")

    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript", "svg"]):
        tag.decompose()

    container = soup.find("main") or soup.find("article") or soup.body or soup

    lines = []
    for el in container.find_all(["h1", "h2", "h3", "h4", "p", "li", "tr"]):
        if el.name == "li" and el.find("a") and len(el.get_text(strip=True)) < 45:
            continue

        if el.name == "tr":
            cells = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)).strip() for c in el.find_all(["th", "td"])]
            cells = [c for c in cells if c]
            if cells:
                lines.append(" | ".join(cells))
        else:
            text = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
            if text:
                lines.append(text)

    deduped = []
    for line in lines:
        if not deduped or deduped[-1] != line:
            deduped.append(line)

    cleaned = "\n".join(deduped)

    anchor = re.search(r"\b(Earnings & Estimates|Per Share Data|Ratios & Margins|Income Statement)\b", cleaned)
    if anchor and anchor.start() > 400:
        cleaned = cleaned[anchor.start():]

    return cleaned.strip()


def clean_plain_text(text: str) -> str:
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line and not set(line) <= {"-", "="}]
    deduped = []
    for line in lines:
        if not deduped or deduped[-1] != line:
            deduped.append(line)
    return "\n".join(deduped).strip()


def load_text(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        return extract_pdf_text(file_path)
    if ext in {".html", ".htm"}:
        raw = file_path.read_text(encoding="utf-8", errors="ignore")
        if "<html" not in raw.lower() and "<body" not in raw.lower() and "<div" not in raw.lower():
            return clean_plain_text(raw)
        extracted = extract_html_text(file_path)
        return extracted if extracted else clean_plain_text(raw)
    return clean_plain_text(file_path.read_text(encoding="utf-8", errors="ignore"))


def compute_total_score(record: dict) -> int:
    keys = ("growth_score", "profitability_score", "safety_dividend_score", "valuation_score")
    total = 0
    for k in keys:
        try:
            val = int(float(record.get(k, 0) or 0))
        except (ValueError, TypeError):
            val = 0
        val = max(0, min(25, val))
        record[k] = val
        total += val

    valid_styles = {"Tech/Growth", "Dividend/Income", "Hybrid"}
    if record.get("style") not in valid_styles:
        record["style"] = "Hybrid"

    record["score"] = total
    return total


def query_model(prompt: str) -> str:
    payload = {
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "format": SCORE_SCHEMA,
        "options": {
            "temperature": 0.15,
            "num_ctx": 16384,
        },
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data.get("response", "")


def write_markdown(record: dict, md_path: Path, source_name: str) -> None:
    catalysts = "\n".join(f"- {c}" for c in record.get("catalysts", [])) or "- None noted"
    risks = "\n".join(f"- {r}" for r in record.get("risks", [])) or "- None noted"
    style = record.get("style", "N/A")
    sub = (
        f"Growth {record.get('growth_score', '-')}/25 | "
        f"Profitability {record.get('profitability_score', '-')}/25 | "
        f"Safety/Div {record.get('safety_dividend_score', '-')}/25 | "
        f"Valuation {record.get('valuation_score', '-')}/25"
    )
    md = f"""# {record.get('company', 'Unknown')} ({record.get('ticker', 'N/A')})

- **Source File:** `{source_name}`
- **Style:** {style}
- **Score:** {record.get('score', 0)} / 100 ({sub})

## Summary
{record.get('summary', '')}

## Financials & Valuation
{record.get('financials_summary', '')}

## Key Catalysts
{catalysts}

## Key Risks
{risks}
"""
    md_path.write_text(md, encoding="utf-8")


def update_top_leaderboard(records: list[dict], out_path: Path) -> None:
    ranked = sorted(records, key=lambda r: float(r.get("score", 0) or 0), reverse=True)[:TOP_N]
    lines = [
        f"# Top {len(ranked)} Ranked Stocks\n",
        "| Rank | Score | Style | Ticker | Company | Summary |",
        "|---:|---:|---|---|---|---|",
    ]
    for i, r in enumerate(ranked, start=1):
        summary = str(r.get("summary", "")).replace("|", "/").strip()
        style = str(r.get("style", "")).replace("|", "/").strip() or "-"
        lines.append(
            f"| {i} | {r.get('score', 0)} | {style} | {r.get('ticker', 'N/A')} | "
            f"{r.get('company', 'Unknown')} | {summary} |"
        )
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    json_dir = OUTPUT_DIR / "json"
    md_dir = OUTPUT_DIR / "reports"
    json_dir.mkdir(parents=True, exist_ok=True)
    md_dir.mkdir(parents=True, exist_ok=True)

    valid_exts = {".html", ".htm", ".txt", ".md", ".pdf"}
    files = sorted(p for p in INPUT_DIR.iterdir() if p.is_file() and p.suffix.lower() in valid_exts)
    records = []

    for file_path in files:
        json_out = json_dir / f"{file_path.stem}.json"
        md_out = md_dir / f"{file_path.stem}.md"

        if json_out.exists():
            try:
                rec = json.loads(json_out.read_text(encoding="utf-8"))
                if rec.get("_prompt_hash") == PROMPT_HASH and rec.get("_model") == MODEL:
                    compute_total_score(rec)
                    records.append(rec)
                    continue
            except json.JSONDecodeError:
                pass

        cleaned_text = load_text(file_path)
        if not cleaned_text:
            print(f"[SKIP - empty] {file_path.name}")
            continue

        print(f"[SCORING] {file_path.name} -> {MODEL}...")
        prompt = f"{CRITERIA_PROMPT}\n\nFINANCIAL DATA:\n{cleaned_text[:MAX_TEXT_CHARS]}"
        raw_json = query_model(prompt)

        try:
            record = json.loads(raw_json)
        except json.JSONDecodeError:
            print(f"[ERROR - bad JSON] {file_path.name}")
            continue

        compute_total_score(record)
        record["_source_file"] = file_path.name
        record["_model"] = MODEL
        record["_prompt_hash"] = PROMPT_HASH
        json_out.write_text(json.dumps(record, indent=2), encoding="utf-8")
        write_markdown(record, md_out, file_path.name)
        records.append(record)

    update_top_leaderboard(records, OUTPUT_DIR / f"top_{TOP_N}.md")
    print(f"Finished. Leaderboard saved to {OUTPUT_DIR / f'top_{TOP_N}.md'}")


if __name__ == "__main__":
    main()
