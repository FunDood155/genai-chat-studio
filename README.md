# GenAI Chat Studio

[Open GenAI Chat Studio](https://genai-chat-studio.vercel.app)

GenAI Chat Studio is a public, no-login web app for the Codomax Digital Solutions Generative AI Internship, Module 03. It demonstrates the Gemini API from Python through multi-turn chat, per-chat system instructions, generation controls, native JSON responses and token telemetry.

| Module objective | Studio feature |
| --- | --- |
| LLM API and API-key authentication | Flask calls Gemini through Google's Python SDK with a server-side credential |
| Prompting and multi-turn context | Separate local conversations, editable system instructions and bounded message history |
| Model parameters | Minimal or Medium thinking effort and 512, 1,024 or 2,048 maximum output tokens |
| Structured responses | Gemini JSON Schema output, strict Pydantic validation, readable fields and copyable JSON |
| Usage and reliability | Provider token counts, estimated costs, clear errors, a kill switch and an edge rate-limit setup |

## Architecture

```mermaid
flowchart LR
    Browser["Browser and localStorage"] -->|"Same-origin JSON"| Flask["Flask on Vercel"]
    Flask -->|"Validated context and server credential"| Gemini["Gemini Generate Content"]
    Gemini -->|"Candidate and usage metadata"| Flask
    Flask -->|"Validated reply and usage"| Browser
```

| Path | Purpose |
| --- | --- |
| `app.py` | Flask entry point, request filtering, security headers and health endpoint |
| `services/` | Request and response schemas, Gemini SDK integration and pricing calculations |
| `templates/` and `public/assets/` | Jinja page, CSS and JavaScript |
| `tests/` | Offline endpoint tests that mock HTTPS at the Gemini SDK transport |

## Run locally on Windows with Git Bash

Use Python 3.12. The app was tested with Python 3.12.16.

```bash
git clone https://github.com/FunDood155/genai-chat-studio.git
cd genai-chat-studio
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
python -m pytest -q
python -m flask --app app run
```

On Linux or macOS, use `python3.12 -m venv .venv` and `source .venv/bin/activate`. Open <http://127.0.0.1:5000>. The UI works with generation disabled. For a local live test, verify that your dedicated Google AI Studio project has free-tier access for this model, enter its key directly in your local `.env`, set `AI_ENABLED=true`, and restart Flask. Keep the local development server bound to loopback. `python -m pip check` verifies installed dependency compatibility. The offline tests do not require credentials.

## Model and limits

The server allowlists `gemini-3.5-flash-lite`. Google documents native structured output and a free tier for text, with eligibility and quota determined by the Google project. The model ignores temperature, so the Studio exposes thinking effort (Minimal by default or Medium) and maximum output tokens (1,024 by default). Thinking can consume part of the output budget. Hidden reasoning is excluded from responses. System instructions guide subsequent turns and can be imperfectly followed.

Each request includes the current prompt (4,000 characters), optional system instructions (2,000 characters) and up to ten complete exchanges from the selected chat. The browser and server keep the latest consecutive pairs that fit the 24,000-character context budget and 128 KiB body limit. Earlier pairs remain in the local chat. Standard replies render as literal text with fenced code blocks. Structured replies require `answer`, `summary` and `key_points`. Invalid, empty or truncated replies generate errors. One browser request may run at a time. The provider request uses a 20-second HTTP timeout and one attempt. Errors leave the draft available for retry.

## Usage and privacy

The usage panel sums available provider counts for one chat or all saved chats in the current browser. Missing counts appear as dashes or partial totals. Failed calls can still use quota, and the ledger marks them even when the provider supplies no counts. Clearing or deleting a chat also removes its local usage entries. The ledger is browser-local and is neither a quota counter nor a bill.

Pricing checked December 5, 2026. Approximate standard paid-tier rates for Gemini 3.5 Flash-Lite text per million tokens are $0.30 for regular input, $0.03 for cached input and $2.50 for output including thinking. Reported cached input is subtracted from regular input. When cached counts are absent, the estimate uses the full input rate as an upper estimate under those prices. Missing or irreconcilable billable counts make the estimate unavailable. There is no explicitly configured cache or storage charge in this app. Verify current rates and project-specific limits in Google AI Studio.

- [Model](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite) · [Pricing](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) · [Quota and rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)
- Chats, drafts and settings are stored in this browser. The prompt, recent context and system instructions are sent to Google for generation. Keep confidential information out of prompts. Clearing local data does not delete provider-side records. See [Google's Gemini API terms](https://ai.google.dev/gemini-api/terms).
- The application does not run chat storage, accounts, analytics or prompt logging. People sharing a browser profile may be able to read its chats. Browser storage can be cleared or filled.

## Deploy on Vercel Hobby

1. Import this GitHub repository into a Hobby project with the Flask framework and Production branch `main`. Vercel discovers `app.py` and serves assets from `public/`. Use the assigned public Production hostname.
2. Leave `AI_ENABLED=false` in Production while setting up protection. In the project's **Firewall → Configure → New Rule**, match **Path equals `/api/chat`** AND **Method equals `POST`**. Choose **Rate Limit**, **Fixed Window**, **60 seconds**, **5 requests**, **IP** and default **429** action. Review and publish. Confirm the rule is within the Hobby allowance with no paid enablement.
3. While generation is disabled, make six requests within the same window from one IP. For example, set `STUDIO_URL` to the public HTTPS origin and run the snippet below from Git Bash. The app should initially respond `503`; a `429` confirms the edge rule intercepted a request. Allow for fixed-window boundaries before repeating a check.
4. Verify the dedicated model and credential with a local live request. Add `GEMINI_API_KEY` directly in **Settings → Environment Variables** as a sensitive Production-only variable. Set Production `AI_ENABLED=true` and redeploy. Leave Preview generation disabled. If protection, free-tier access or credential verification is blocked, keep Production disabled.
5. Open the public hostname without logging in. Test a short two-turn conversation and a new chat, then test the system instruction and JSON mode. Check the token ledger and refresh to verify local history.

```bash
for attempt in {1..6}; do
  curl -sS -o /dev/null -w '%{http_code}\n' \
    -H 'Content-Type: application/json' \
    --data '{"prompt":"Firewall check while generation is disabled"}' \
    "${STUDIO_URL%/}/api/chat"
done
```

The edge limit is per IP and can vary by edge region. Distributed traffic can still exhaust shared provider quota. The app has no separate global daily budget. To shut generation down, set Production `AI_ENABLED=false` and redeploy. Bring the firewall into effect before enabling a public build. If an older enabled deployment is still reachable by a deployment-specific URL, protect or retire that deployment from the project dashboard.

- [Flask on Vercel](https://vercel.com/docs/frameworks/backend/flask) · [Vercel WAF rate limiting](https://vercel.com/docs/vercel-firewall/vercel-waf/rate-limiting)
