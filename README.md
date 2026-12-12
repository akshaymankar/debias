# DEbias

Paste a link to a news article. The app fetches the page, extracts the
article's title and text, sends it to the Thaura API, and returns the article
marked up like a proof sheet: passages whose wording carries bias are
highlighted, numbered, and explained in the margin, with a neutral rephrasing
suggested for each.

Built for reading coverage of Palestine critically, but it flags biased
language in whichever direction it points.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 in your browser. `PORT` changes the port;
`FLASK_DEBUG=1` turns on the debug reloader.

## API key

1. In Thaura, open the account menu (your name at the bottom of the sidebar) → **API**.
2. **Create API key**, and **Add credit** (the API is prepaid).
3. Put the key in `.env` next to `app.py` as `THAURA_API_KEY=...` (direnv
   users: the `.envrc` loads the flake, the app loads the `.env` itself), or
   export it in the shell.

The app calls `https://backend.thaura.ai/v1` with the model `thaura`, using
JSON mode so the annotations come back as structured data. Pricing is
$0.50 per million input tokens and $2.00 per million output tokens; a long
article annotated end to end costs a fraction of a cent.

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
  and title with trafilatura, and sends the text to the model with a system
  prompt defining the bias categories: loaded language, obscured agency,
  euphemism, unverified claims, dehumanization, false balance, and framing
  by omission.
- The model receives the headline ahead of the body and returns both back as
  segments, copying the text exactly and attaching a note (category,
  explanation, neutral alternative) where bias attaches. The page renders
  the segments, highlighting the noted ones; the headline is annotated in
  place at the top of the page, and note numbers run from the headline into
  the body. Clicking a highlight jumps to its margin note.
- Articles are truncated at 20,000 characters before being sent.
- The same call also scores the article against a three-criterion rubric
  (Rahmung & Sprache, Quellenauswahl, Dargestellte Einseitigkeit, each 0–5,
  derived from counted metrics). The assessment panel above the article opens
  with just the three scores; clicking a score reveals its reasoning, and the
  counts and German summary appear alongside. If the model skips the scoring
  block, the page falls back to the proof sheet alone.
- Annotations are cached on disk (`cache.py`), keyed by URL: submitting the
  same link again serves the stored result and skips both the fetch and the
  API call. Tick **Analyze again, ignoring the cache** on the form to force a
  fresh analysis. Entries expire after a week.

The cache writes one JSON file per URL under `./cache/` (created on demand).
Two environment variables change it: `CACHE_DIR` (the directory) and
`CACHE_TTL_HOURS` (expiry, default 168). Cache write failures are logged and
otherwise ignored, so the app works fine without a writable cache.

## Notes and limits

- Some news sites block scrapers or require JavaScript; those will fail to
  fetch. Pasting the article text instead would be a natural next feature.
- `FLASK_DEBUG` is off by default. Turn it on only for development, and run
  behind a WSGI server before exposing the app beyond your own machine.
