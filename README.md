# stock-HOMEY-mistral-smalls

Local, zero-API-cost equity screening and fundamental grading using Ollama (`mistral-small:latest` by default via `BUDDY_MODEL`). Parses financial statement snapshots and research files (`.html`, `.htm`, `.txt`, `.md`, `.pdf`) and outputs structured JSON grades and rankings without sending watchlists or filings to third-party cloud APIs.

## Quick Start

1. **Pull the model in Ollama:**
   ```bash
   ollama pull mistral-small:latest
   pip install requests beautifulsoup4 pypdf
   python3 score_stocks_v2.py
   {
  "ticker": "NVDA",
  "score": 88,
  "category": "Growth / Tech",
  "bull_case": "Strong revenue acceleration, expanding gross margins, fortress balance sheet.",
  "risk_flags": ["High valuation multiple", "Customer concentration"]
}
   
