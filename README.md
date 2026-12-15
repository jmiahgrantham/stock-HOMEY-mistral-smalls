# stock-HOMEY-mistral-smalls

Local stock grader using Ollama (`mistral-small:latest` by default via `BUDDY_MODEL`). Feeds SEC filings or saved research files (`.html`, `.txt`, `.md`, `.pdf`) into a local LLM and outputs JSON scores—no API keys, no cloud uploads.

## Run It
```bash
ollama pull mistral-small:latest
python3 score_stocks_v2.py
