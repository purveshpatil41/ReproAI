# ReproAI

### From bug report to verified reproduction evidence.

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![Gemma 4](https://img.shields.io/badge/AI-Gemma_4-4285F4)
![Playwright](https://img.shields.io/badge/Browser-Playwright-2EAD33)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![Tests](https://img.shields.io/badge/Tests-44_passing-brightgreen)
![Live validation](https://img.shields.io/badge/Live_reproduction-Ollama_verified-brightgreen)

**ReproAI is a visual bug reproduction agent that turns natural-language bug reports into browser actions, deterministic verification, screenshot evidence, and executable Playwright regression tests.** Built for HACKCEMBER'26 at Parul University.

> **Validation disclosure:** Full live autonomous reproduction has been verified locally with **Ollama `gemma4:e2b`**: **108.159 seconds**, **6 autonomous actions**, **$0.00 expected versus -$20.00 displayed**, and **26 valid screenshots**. The generated regression fails on the buggy original and passes on a fixed temporary copy. Gemini cloud execution remains blocked by repeated 503 responses; Hugging Face returned HTTP 402. The separate five-step, $64/$44 example and published screenshots below remain explicitly **simulated**. The test badge describes a local 44-test run, not hosted CI.

## The problem

A report like “the cart total is wrong after removing an item” leaves engineers to discover the missing steps, reproduce the state, gather evidence, and write a regression test. Screenshots alone cannot prove that the application's arithmetic is correct, and a model's claim that a bug exists is insufficient evidence.

## The solution

ReproAI combines visual reasoning with controlled browser execution. Gemma selects a browser action from the current screenshot and DOM element map. Playwright executes that action. Python independently checks the resulting cart state. A verified reproduction produces Markdown and JSON reports plus a selector-based regression test.

The hackathon MVP targets a controlled e-commerce application with an intentional stale-discount bug. The browser layer and visual grounding are reusable; the current verifier and generated assertion are specific to this cart scenario.

## Architecture

```mermaid
flowchart TD
    U[Bug report + approved local URL] --> UI[Streamlit dashboard]
    UI --> A[ReproAgent]
    A --> B[Playwright BrowserController]
    B --> O[DOM elements + selectors + raw screenshot]
    O --> S[Pillow Set-of-Mark annotation]
    S --> C[GemmaClient: screenshot + prompt + native tools]
    C --> R{Provider selection}
    R --> G1[Gemini Gemma 4 31B]
    G1 -->|Transient failure after bounded retries| G2[Gemini Gemma 4 26B]
    G2 -->|Transient failure after bounded retries| HF[Hugging Face Gemma 4]
    R -->|Direct mode| HF
    R -->|Direct local mode| OL[Ollama gemma4:e2b]
    G1 --> V[Validate one AgentAction]
    G2 --> V
    HF --> V
    OL --> V
    V --> B
    B --> D[Deterministic Decimal-based verifier]
    D -->|Continue exploration| A
    D --> E[Run result + screenshots + action history]
    E --> P[JSON / Markdown reports]
    E -->|Verified reproduction only| T[Executable Playwright regression test]
```

### Observe → Reason → Act → Verify

1. **Observe:** capture the page and extract visible interactive DOM elements, CSS selectors, and bounding boxes.
2. **Reason:** send the annotated screenshot, bug report, element list, and execution history to Gemma with native browser tool declarations.
3. **Act:** validate the returned action and execute one `click`, `type`, `scroll`, or `navigate`. A `finish` action ends exploration without proving a bug.
4. **Verify:** independently read the cart and calculate expected monetary values with `Decimal`. Preserve screenshots and verification details after each step.

**Set-of-Mark grounding** draws red bounding boxes and numbered badges over interactive elements. The model selects an element ID rather than guessing screen coordinates. IDs refresh after each observation; resolved CSS selectors are recorded for regression playback. DOM extraction replaces a separate image-segmentation model.

### Provider architecture

| Selection | Route | Notes |
| --- | --- | --- |
| `LLM_PROVIDER=gemini` | Gemini 31B → Gemini 26B → Hugging Face Gemma 4 | Hugging Face fallback requires `HF_TOKEN`; fallback follows transient failures, not every error. |
| `LLM_PROVIDER=huggingface` | Hugging Face directly | Uses configured model and inference provider. Billing and model availability apply. |
| `LLM_PROVIDER=ollama` | Local Ollama directly | Uses the official Python SDK; no automatic model download. |

A successful, validated response makes that provider/model **sticky** for subsequent steps in the same client. Retries repeat inference calls, never already executed browser actions. Request timeouts and backoff use the remaining execution budget. SDK timeouts do not provide hard process cancellation; the final cloud validation used an external 120-second process limit. The successful local CPU validation used a 600-second agent budget.

Ollama defaults to a 4096-token context and `think=False` to reduce latency. If thinking control is explicitly unsupported, the adapter retries without that parameter within the remaining request budget. `OLLAMA_THINK=auto` omits it from the outset.

## Features and stack

- Natural-language investigation input and live Streamlit execution logs.
- Screenshot annotation, before/after evidence, and recorded action history.
- Pydantic action contracts and browser-level navigation restrictions.
- Coupon lifecycle tracking and strict DOM validation to reduce false positives.
- Deterministic JSON/Markdown reports and downloadable Playwright regression tests.
- Clearly labelled simulated mode for reproducible offline demonstrations.
- Bounded steps, deadline-aware inference, transient-error retries, and browser cleanup.

| Component | Technology |
| --- | --- |
| Agent and verification | Python, Pydantic, `decimal` |
| Browser execution | Playwright / Chromium |
| Visual grounding | Pillow + DOM bounding boxes |
| Runtime reasoning | Gemma 4 via `google-genai`, `huggingface_hub`, or `ollama` |
| Dashboard | Streamlit |
| Configuration and testing | `python-dotenv`, pytest |
| Controlled demo | HTML, CSS, JavaScript |

## Quick start

Python 3.13 is the tested development environment. Run commands from the repository root.

```powershell
git clone https://github.com/purveshpatil41/ReproAI.git
cd ReproAI
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m streamlit run app.py
```

On macOS/Linux, use `.venv/bin/python` in place of `.\.venv\Scripts\python.exe` and `cp .env.example .env` to create the configuration file.

### Environment configuration

Edit `.env` locally. It is ignored by Git. Keep only real credentials in that file, never in source code or reports.

| Variable | Default/example | Purpose |
| --- | --- | --- |
| `LLM_PROVIDER` | `gemini` | Select `gemini`, `huggingface`, or `ollama`. |
| `GEMINI_API_KEY` | Your private key | Required for direct Gemini mode. |
| `GEMMA_MODEL` | `gemma-4-31b-it` | Primary Gemini model. |
| `GEMMA_FALLBACK_MODEL` | `gemma-4-26b-a4b-it` | Secondary Gemini model. |
| `HF_TOKEN` | Your private inference token | Required for direct Hugging Face or its fallback. |
| `HF_MODEL` | `google/gemma-4-26B-A4B-it` | Hugging Face model ID. |
| `HF_PROVIDER` | `auto` | Hugging Face inference-provider selection. |
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama server address. |
| `OLLAMA_MODEL` | `gemma4:e2b` | Separately installed local Gemma 4 model. |
| `OLLAMA_NUM_CTX` | `4096` | Local context size; larger contexts need more memory. |
| `OLLAMA_THINK` | `false` | `false`, `true`, or `auto`. |

For local inference, install/start Ollama and prepare the model separately, then select `LLM_PROVIDER=ollama`. This repository does not download models. Live local reproduction with `gemma4:e2b` has been verified; see the validation results below. Cloud mode sends the demo screenshot and prompt to the selected service; use synthetic data for demonstrations.

### Run the demo

1. Open the Streamlit URL shown in the terminal.
2. Keep the default local `demo_site/index.html` target. Alternatively, serve it with `python -m http.server 8000 --directory demo_site` and use `http://localhost:8000`.
3. Enter: **“The cart total becomes incorrect when I apply a discount coupon and remove an item.”**
4. For the verified offline demonstration, enable **Simulated Demo Mode (API Outage Fallback)**. This executes a fixed action sequence, not live model reasoning.
5. Click **Start Investigation**, inspect screenshots and expected/actual totals, and download the reports and regression test.

For live provider execution, leave simulated mode disabled and configure a working provider. Local Ollama reproduction has been validated; cloud-provider end-to-end reproduction remains unverified. Individual live runs can take different actions and have different durations.

## Demonstration and evidence

The verified simulated sequence is:

1. Add Wireless Headphones ($100).
2. Add Mechanical Keyboard ($80).
3. Enter `SAVE20`.
4. Apply the 20% coupon: subtotal $180, discount $36, total $144.
5. Remove the headphones: subtotal becomes $80, but the discount incorrectly remains $36.

The correct remaining discount is **$16**, so the expected total is **$64**. The buggy application displays **$44**.

**Simulated execution, real browser evidence — final annotated state:**

![Simulated demo: numbered interactive elements and stale $36 discount on an $80 subtotal](docs/evidence/step_05_after_annotated.png)

[Raw screenshot](docs/evidence/step_05_after_raw.png) · [Markdown report](docs/evidence/simulated_report.md) · [JSON report](docs/evidence/simulated_report.json) · [Executable regression example](docs/evidence/regression_example.py)

The published reports retain the recorded simulated results. Machine-specific paths were normalized for sharing, and the example test resolves the demo path relative to the repository. These artifacts are not evidence of live autonomous model reasoning.

### Sample regression assertion

The generated test replays recorded CSS selectors and asserts the correct total:

```python
page.locator('#add-headphones').first.click()
page.locator('#add-keyboard').first.click()
page.locator('#coupon-input').first.fill('SAVE20')
page.locator('#apply-coupon-btn').first.click()
page.locator('#remove-headphones').first.click()
assert page.locator('#total-value').inner_text().strip() == '$64.00'
```

Run the complete published example:

```powershell
.\.venv\Scripts\python.exe -m pytest docs/evidence/regression_example.py -q
```

**Expected result: failure on the intentionally buggy site** (`$44.00` actual versus `$64.00` expected). The automated suite separately verifies that generated tests pass after correcting discount recalculation in a temporary copy; the original demo remains buggy.

## Validation status

| Check | Actual result |
| --- | --- |
| Automated suite | **44 passing tests**, including mocked provider tests and real Playwright integration tests. |
| Simulated end-to-end reproduction | **5 steps**, 3.087 seconds in the recorded run. This is not a live inference latency measurement. |
| Simulated deterministic verification | **$64.00 expected / $44.00 actual**; stale discount confirmed. |
| Simulated evidence | 20 valid PNGs checked in the recorded simulated run; 10 selected after-action screenshots published here. |
| Generated regression | Fails on buggy demo; passes on a fixed temporary copy. |
| Final live Gemini-first attempt | Both Gemini models returned 503; Hugging Face fallback returned 402. Zero actions completed, stopped within nine seconds. |
| Full live autonomous reproduction | **Verified locally with Ollama `gemma4:e2b`**, simulation disabled: **108.159 seconds**, **6 autonomous actions**, within a 600-second CPU budget. |
| Live deterministic verification | **$0.00 expected / -$20.00 displayed** after removing the only discounted item; the old $20 discount remained on an empty cart. |
| Live evidence and reports | **26 PNGs validated** (probe plus E2E screenshots); JSON and Markdown reports generated and checked. |
| Live regression test | Generated from actual model-selected actions; **fails on buggy original and passes on a fixed temporary copy**. |
| Local Ollama capabilities | Combined screenshot input and native tool calling verified; 4096-token context with no observed truncation. |

The successful live run was not the simulated five-step sequence. Gemma independently chose: add headphones → remove headphones → enter `SAVE20` → add headphones → apply coupon → remove headphones. The final empty cart displayed `-$20.00`; reports format the same numeric value as `$-20.00`. This negative-currency formatting discrepancy does not change the verification result.

Live validation artifacts are retained locally under `artifacts/reports/ollama_live_validation/20261229_164801/` and `artifacts/screenshots/ollama_live_20261229_164801/`. These runtime directories are ignored by Git; the published `docs/evidence/` files remain simulated evidence. Timing is a recorded result, not a performance guarantee.

Run the maintained suite without external inference:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

## Project structure

```text
ReproAI/
├── app.py                   # Streamlit dashboard and labelled simulated client
├── agent.py                 # Observe–Reason–Act–Verify orchestration
├── gemma_client.py          # Gemini, Hugging Face, and Ollama adapters
├── browser.py               # Playwright controller and URL restrictions
├── visual_grounding.py      # Numbered screenshot overlays
├── verifier.py              # Deterministic cart validation
├── schemas.py               # Pydantic action/run/evidence contracts
├── report.py                # JSON and Markdown generation
├── regression_test.py       # Selector-based Playwright test generation
├── demo_site/               # Intentionally buggy TechMart application
├── tests/                   # Unit and browser integration tests
├── docs/evidence/           # Curated, explicitly simulated demo evidence
├── artifacts/               # Ignored runtime screenshots and reports
├── .env.example             # Configuration template; no real credentials
├── requirements.txt
├── AGENTS.md                # Repository collaboration instructions
└── HANDOFF.md               # Current development handoff
```

## Limitations

- Local Ollama live reproduction is verified for the controlled stale-discount scenario. Gemini and Hugging Face end-to-end execution remain unverified because of availability/billing failures.
- The current verifier and generated `#total-value` assertion target the stale-discount cart scenario. Other seeded demo bugs are not supported end-to-end.
- Allowed targets are local HTTP(S) hosts or files inside `demo_site/`; arbitrary public-site investigation is outside the MVP.
- Set-of-Mark depends on visible DOM elements. Canvas interfaces, complex frames, and unstable selectors need additional handling.
- A 4096-token context may truncate long histories. No truncation occurred in the recorded live run; broader CPU latency and tool-call reliability still need repeated measurement.
- Deadlines bound requests and retry scheduling, but do not guarantee hard cancellation of all in-flight SDK/browser work. The dashboard deadline is not a strict process timeout.
- Reports currently contain the target URL and file paths. Review artifacts before sharing. Simulated provenance is explicit in the curated evidence and dashboard; the run schema does not enforce a separate provenance field.
- Dependency minimum versions are listed; the environment is not lockfile-pinned. No hosted CI result is claimed.

## Next steps

1. Repeat the successful local `gemma4:e2b` reproduction across more reports and measure reliability and latency distributions.
2. Add reliable overall cancellation and measure provider latency and success rates.
3. Generalize verification strategies and regression assertions to additional bug types.
4. Improve selector durability, context budgeting, and browser coverage.
5. Add CI, pinned dependencies, and stronger provenance metadata for shareable reports.

The current submission demonstrates the complete browser, verification, evidence, and regression pipeline in both simulated mode and a verified local Ollama run. Cloud-provider validation and broader reliability testing remain future work.

## Deployment & Live Demo

### Permanent static showcase

- **Project showcase:** [reproai.purveshpatil442.workers.dev](https://reproai.purveshpatil442.workers.dev)
- **Interactive buggy application:** [reproai.purveshpatil442.workers.dev/demo/](https://reproai.purveshpatil442.workers.dev/demo/)

The permanent Cloudflare Workers deployment serves the static files in `website/`: project information, recorded simulated evidence, and an unchanged interactive copy of the controlled buggy store. Visitors can manually reproduce the cart bug. **It does not run Streamlit, Playwright, Ollama, or the Python agent.** The local live validation results above are newer than the static showcase's original simulated-evidence presentation.

### Temporary full-agent access through Cloudflare Tunnel

The full Streamlit agent can be accessed remotely through Cloudflare Tunnel while **Streamlit, Ollama, and Playwright run on the host machine**. Cloudflare forwards the dashboard traffic; inference and browser automation stay on the host. This setup is separate from the permanent static website.

After installing the project dependencies and `cloudflared`, ensure Ollama is running with `gemma4:e2b` installed. Set the following in the host's ignored `.env`:

```dotenv
LLM_PROVIDER=ollama
OLLAMA_MODEL=gemma4:e2b
OLLAMA_HOST=http://localhost:11434
OLLAMA_NUM_CTX=4096
OLLAMA_THINK=false
```

From the repository root, start Streamlit in terminal 1:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
```

In terminal 2, create the temporary tunnel:

```powershell
cloudflared tunnel --url http://127.0.0.1:8501
```

Share the generated HTTPS `trycloudflare.com` URL with the judges. The URL is temporary and may change when the tunnel restarts. Keep the host awake and both terminal processes and Ollama running throughout the demonstration. Stop the tunnel when the demonstration ends. A basic Quick Tunnel link is public to anyone who has it; use Cloudflare Access for restricted sharing. See [Cloudflare's preview instructions](https://developers.cloudflare.com/pages/how-to/preview-with-cloudflare-tunnel/).

In the dashboard, leave **Simulated Demo Mode unchecked**, select the default host-local demo target, and set the **Overall Deadline to 600 seconds** for CPU inference. The target is interpreted on the host, not the judge's machine. The agent's existing URL restrictions do not permit the public Workers storefront as an investigation target; use the bundled demo or approved localhost URL.

**Timeout caveat:** the committed dashboard currently sets a 30-second per-request timeout, independently of the overall deadline. The recorded 108.159-second validation used a 600-second request allowance, and its slowest decision took 45.863 seconds. Setting only the dashboard's overall deadline to 600 seconds does not raise that request limit. The tunnel changes accessibility, not inference speed or timeout behavior. Remote tunnel access instructions are provided here; an end-to-end judge connection through a tunnel has not been validated in this run.

### Static deployment source and configuration

The static showcase source remains in [`website/`](website/README.md). To deploy it through Workers from the repository root:

```bash
npx wrangler deploy --assets=./website --name=reproai --compatibility-date=2026-12-17
```

The existing Cloudflare Pages alternative is also preserved: framework **None**, root directory **website**, build command **exit 0**, output directory **.**, production branch **main**, and no environment variables. See [deployment instructions](website/README.md) for local preview and Pages configuration. Publish only the static website folder, never `.env`, the virtual environment, or the full agent's runtime files.
