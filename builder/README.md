# Builder tools

Command-line scripts that work with NixNet Job Command. They talk only to your configured app (`http://127.0.0.1:8742` by default, or `--url` / `NJC_URL`), never submit applications, and never send mail or messages.

| Script | Purpose | Dependencies |
|---|---|---|
| `gen_custom_answers.py` | Generate profile-grounded custom answers from a jobs JSON file offline. | Python 3.9+ stdlib |
| `markdown_tool.py` | Export every tracked role to one `.md` file per role, or import a folder of `.md` files. | Python 3.9+ stdlib |
| `resume_tool.py` | Tailor per-job Markdown CVs from `data/resumes/master.md`, optionally sharpen via a local OpenAI-compatible LLM (strict truth guard), rebuild edited `.md` files, and compile PDFs via local headless Chrome/Chromium/Brave. | Python 3.9+ stdlib |
| `auto_prep.py` | Deep batch pre-flight pipeline: live ATS crawl (Greenhouse/Ashby/Lever public APIs) + per-job tailored CV & PDF + custom answers + fill readiness score + single consolidated missing-facts prompt. | Python 3.9+ stdlib |
| `form_filler.py` | Open a job in your signed-in Chrome/Brave (`--cdp`) or persistent profile, upload the tailored PDF, fill verified fields up to the final review page, upload a verification screenshot, and stop for you to read and click Submit. | Playwright (`uv run --with playwright`) |

## Quick examples

```bash
# 1. Batch-prepare the top 5 roles in your queue (crawl live ATS + tailor CVs + build PDFs + check missing facts)
python3 builder/auto_prep.py --top 5 --sync-user --interactive

# 2. Tailor one role with a local LLM sharpening pass (zero cloud tokens, strict truth guard)
python3 builder/resume_tool.py tailor J-001 --llm-url http://localhost:11434/v1 --llm-model qwen3:30b

# 3. Edit a tailored .md file by hand, then rebuild its PDF in <1s
python3 builder/resume_tool.py rebuild J-001 data/resumes/tailored/Alex_Rivera_Acme_Cloud_J-001.md

# 4. Fill the form in your signed-in Chrome/Brave up to the final Review page (never submits)
uv run --with playwright python3 builder/form_filler.py J-001 --cdp http://127.0.0.1:9222
```
