# Apophenia

Apophenia is a local-first Chrome extension plus FastAPI BFF that observes non-administrative browsing, stores bounded derived summaries through Orket's generic extension runtime, nudges on high-significance observations, and produces one evidence-backed daily SVG when the observations support it.

Authoritative planning and contract documents live in `C:\Source\Orket\docs\projects\future\apophenia`.

## Components

- `src/apophenia_bff`: FastAPI BFF, Orket runtime client, observation classifier flow, memory writes, daily diagram generation, SVG sanitizer.
- `extension`: MV3 Chrome extension shell, Readability extraction bundle, background worker, content observer, new-tab diagram viewer.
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
python scripts/browser_probe.py
```
