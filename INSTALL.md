# Install Apophenia

## BFF

```powershell
cd C:\Source\Orket-Extensions\Apophenia
python -m pip install -e ".[dev]"
copy config.toml.example config.toml
notepad config.toml
apophenia-bff --config config.toml
```

Set `bff.allowed_extension_origin` after Chrome assigns the unpacked extension ID.

Optional model pinning:

```toml
[llm]
provider = "ollama"
model = "qwen2.5-coder:7b"
```

Use `provider = "lmstudio"` with the exact loaded LM Studio model id, or leave both values blank to let Orket choose.

## Extension

```powershell
cd C:\Source\Orket-Extensions\Apophenia\extension
npm install
npm run bundle
```

Then open `chrome://extensions`, enable Developer mode, choose "Load unpacked", and select `C:\Source\Orket-Extensions\Apophenia\extension`.
Click the Apophenia toolbar icon to open the daily diagram viewer in its own extension tab.

## Runtime Requirements

- Orket generic extension runtime running on `http://127.0.0.1:8082`.
- Local LLM provider reachable through Orket for classification and daily diagram verification.
- BFF bound to `127.0.0.1` or `::1`.
- Chrome extension origin configured in `config.toml`.

## Proof Commands

```powershell
python -m pytest -q -p no:cacheprovider
python scripts/live_smoke.py --orket-root C:\Source\Orket
python scripts/live_smoke.py --orket-root C:\Source\Orket --provider ollama --model qwen2.5-coder:7b
python scripts/browser_probe.py
python -m build --sdist --wheel
```
