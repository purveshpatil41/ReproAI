# ReproAI development handoff

## Current state

Read AGENTS.md before implementation. Preserve mentor mode unless implementation is explicitly requested.

The agent, cart verifier, browser restrictions, screenshot grounding, reports, generated regression tests, and Streamlit dashboard are implemented. GemmaClient supports Gemini, Hugging Face, and direct Ollama selection. Runtime models are restricted to Gemma 4. See README.md for configuration and architecture.

## Verified results

- 44 automated tests pass, including mocked provider tests and real browser integration tests.
- Recorded simulated reproduction: 5 actions, 3.087 seconds, expected $64.00 versus actual $44.00.
- Generated regression fails on the buggy site and passes on a fixed temporary copy.
- Curated evidence in docs/evidence is explicitly simulated; paths were normalized for publication.
- Complete live autonomous reproduction remains unverified.

## Provider blockers and next checkpoint

- Final Gemini-first live run: both Gemini models returned 503; Hugging Face fallback returned HTTP 402. No actions completed. No further retries were performed.
- Coordinators approved Hugging Face inference for Gemma 4; the former Gemini-only requirement is superseded.
- Local Ollama SDK integration and mocked tests are complete. The user is preparing gemma4:e2b separately.
- Live local testing requires the user's confirmation. Do not download models or start inference while waiting.
- SDK request timeouts and backoff use the remaining deadline, but are not hard process cancellation. The final cloud validation used an external 120-second process limit and stopped within nine seconds.

## Repository finalization

README and configuration documentation describe actual results and limitations. Runtime artifacts stay ignored; selected synthetic demo evidence is published in docs/evidence. Never commit .env or credentials.

Run checks from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The published regression example is intentionally expected to fail on the buggy original:

```powershell
.\.venv\Scripts\python.exe -m pytest docs/evidence/regression_example.py -q
```
