# Clicky for Windows

An AI buddy that lives next to your cursor. Hold **ctrl + alt** and ask a question. Clicky sees your screen, answers out loud, and flies over to point at the thing you need.

This is a Python port of the open-source macOS app [farzaa/clicky](https://github.com/farzaa/clicky) (MIT), rebuilt for Windows with PySide6. Every feature of the open-source version is carried over. See [docs/PORTING_NOTES.md](docs/PORTING_NOTES.md) for the file-by-file map and the decisions made along the way, and [docs/ROADMAP.md](docs/ROADMAP.md) for the next step: letting Clicky take actions.

## Requirements

- Windows 10 (2004+) or Windows 11
- Python 3.12
- API keys for [Anthropic](https://console.anthropic.com) and [ElevenLabs](https://elevenlabs.io). For speech to text, an [AssemblyAI](https://www.assemblyai.com) key is recommended; otherwise it falls back to OpenAI or the built-in Windows recogniser.

## Run it

```bash
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

Open `.env` and fill in `ANTHROPIC_API_KEY`, `ELEVENLABS_API_KEY` and `ASSEMBLYAI_API_KEY`. Then:

```bash
.venv\Scripts\python -m clicky
```

You can also double-click `run_clicky.bat`. On first launch the Clicky panel opens. Hit **Start** to meet Clicky, then hold **ctrl + alt**, talk, and let go.

Left-click the tray icon (near the clock) any time to open the panel.

## Shipping it to other people

Don't put your keys on other people's PCs. Deploy the Cloudflare Worker in `worker/` (see [AGENTS.md](AGENTS.md#build--run)), set `CLICKY_WORKER_URL` in `.env`, and remove the keys from `.env`.

## Tests

```bash
.venv\Scripts\python -m pytest
```

## License

MIT, same as the original. See [LICENSE](LICENSE).
