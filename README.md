# Bias Reader

Paste a link to a news article. The app fetches the page, extracts the
article's title and text, and redisplay it in a clean reading view.

Built for reading coverage of Palestine critically. Flagging of biased
language (loaded terms, obscured agency, euphemism, unverified claims,
dehumanization, false balance, framing by omission) is the next step: the
plan is to send the extracted text to the Thaura API and render the article
marked up like a proof sheet, with the margin column already reserved in the
design. That step needs an API key with credit (account menu → API); until
then the app is fetch, extract, redisplay.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 in your browser. No API key is needed for what the
app does now. `PORT` changes the port; `FLASK_DEBUG=1` turns on the debug
reloader.

## Nix

A flake is included (`flake.nix` + `package.nix`, pinned to the current
nixpkgs stable branch; switch the input to `nixpkgs-unstable` if you prefer).

- `nix develop` — a shell with Python and all dependencies. Run `python app.py`
  inside it.
- `nix build` — builds the `bias-reader` package into `./result`. The command
  is `result/bin/bias-reader`.
- `nix run` — builds and runs it in one step.

The derivation copies the source into the Nix store; the source filter in
`package.nix` excludes `.env`, `venv` and `__pycache__` so nothing local
leaks into the store.

## How it works

- `app.py` fetches the URL (with a guard against private/internal addresses,
  so the tool can't be pointed at your network), extracts the article text
  and title with trafilatura, and renders the text as paragraphs.
- Articles are truncated at 20,000 characters.

## Notes and limits

- Some news sites block scrapers or require JavaScript; those will fail to
  fetch. Pasting the article text instead would be a natural next feature.
- `FLASK_DEBUG` is off by default. Turn it on only for development, and run
  behind a WSGI server before exposing the app beyond your own machine.
