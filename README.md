# Apophenia

Apophenia is a local-first Chrome extension plus FastAPI BFF that observes non-administrative browsing, stores bounded derived summaries through Orket's generic extension runtime, nudges on high-significance observations, and produces one evidence-backed daily SVG when the observations support it.

The authoritative Orket-side contract lives in `C:\Source\Orket\docs\specs\APOPHENIA_EXTERNAL_EXTENSION_CONTRACT.md`. Completed planning history lives in `C:\Source\Orket\docs\projects\archive\apophenia\2026-05-09-CLOSEOUT`.

## Components

- `src/apophenia_bff`: FastAPI BFF, Orket runtime client, observation classifier flow, memory writes, daily diagram generation, SVG sanitizer.
- `extension`: MV3 Chrome extension shell, Readability extraction bundle, background worker, content observer, toolbar-opened diagram viewer.
- `tests`: unit and integration tests for the BFF and extension package contracts.

## Verification

```powershell
python -m pytest -q -p no:cacheprovider
python -m compileall -q src tests
cd extension
npm install
npm run bundle
npm run check
npm audit --json
python -m build --sdist --wheel
```

Live browser and live Orket/LLM validation:

```powershell
python scripts/live_smoke.py --orket-root C:\Source\Orket
python scripts/live_smoke.py --orket-root C:\Source\Orket --provider ollama --model qwen2.5-coder:7b
python scripts/browser_probe.py
```

## Model Selection

Apophenia uses Orket's generic extension runtime model catalog and generation endpoint. To pin a local model, set `[llm].provider` and `[llm].model` in `config.toml`. Supported providers are `ollama`, `lmstudio`, and `openai_compat`; blank values use Orket's default resolution.

## License

MIT
