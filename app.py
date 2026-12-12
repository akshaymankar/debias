"""DEbias: paste an article link, get it back annotated for biased language.

Flask app. Fetches the page, extracts the article text, sends it to the
Thaura API, and renders it marked up like a proof sheet: passages whose
wording carries bias are highlighted, numbered, and explained in the margin.
"""

import ipaddress
import json
import logging
import os
import re
import socket
import time
from html import escape
from urllib.parse import urlparse

import requests
import trafilatura
from dotenv import load_dotenv
from flask import Flask, render_template, request
from markupsafe import Markup
from openai import OpenAI

import cache

load_dotenv()
# When run from an installed wrapper, also look for .env next to app.py.
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("bias-reader")

MAX_ARTICLE_CHARS = 20_000
REQUEST_TIMEOUT = 25
API_TIMEOUT = 180

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; DEbias/1.0; +local media-literacy tool)"
}

CATEGORIES = [
    "Loaded language",
    "Obscured agency",
    "Euphemism",
    "Unverified claim",
    "Dehumanization",
    "False balance",
    "Framing by omission",
    "Other",
]

SYSTEM_PROMPT = f"""You are a careful media-literacy editor. You receive a news article:
its headline on the first line (when the headline is known), then a blank line,
then the body text.
Your job: find the language that brings bias into the article, wherever that bias points and against whichever party.

Flag these kinds of bias:
- Loaded or emotive terms instead of neutral description
- Passive voice or agentless wording that obscures who did what ("lives were lost", "clashes erupted")
- Euphemisms that soften violence or policy ("collateral damage", "targeted operation")
- Unverified or single-source claims stated as plain fact
- Dehumanizing or collective-blaming language about any people
- False balance: presenting a documented finding and its denial as equally weighted
- Framing by omission: wording that erases context the sentence needs

Flag bias in every direction; do not decline to flag language because of which side it favors.
The headline can carry bias too; flag it like any other passage.
For each flagged passage give the category (choose from: {", ".join(CATEGORIES)}), a short
explanation of why the wording is biased, and a neutral alternative phrasing.

Return ONLY a JSON object of this shape:
{{
  "title": "the article's title, or an empty string if unknown",
  "segments": [
    {{"text": "exact copy of a piece of the article (headline and body)",
      "note": {{"category": "one of the categories", "explanation": "...", "neutral": "..."}}}},
    {{"text": "exact copy of the next piece", "note": null}}
  ],
  "scoring": {{"zaehlungen": {{}}, "kriterien": [], "zusammenfassung": ""}}
}}

Rules:
- Concatenating the segments' text must reproduce the article in full, word for word:
  the headline, then the body. (The blank line between them may be left out.)
- Split the text only where an annotation attaches; keep unannotated passages as larger segments.
- Where possible, attach the note to the smallest phrase that carries the bias, splitting the
  sentence around it.
- Do not add commentary, do not summarize, do not change any words.

Zusätzlich bewertest du den Artikel nach drei Kriterien und lieferst das Ergebnis
im Feld "scoring". Bewerte streng nach den Kriterien und ihren Ankerpunkten. Nur
Bias, der im Text tatsächlich erkennbar ist, wird gemeldet; „kein Bias erkennbar"
ist ein gültiges Ergebnis. Du spekulierst nicht über Absichten von Autoren oder
Medien. Alle Regeln gelten symmetrisch, egal welche Perspektive sie trifft.

Kriterium 1 — id: "rahmung", name: "Rahmung & Sprache"
Definition: Wie der Artikel etwas sagt: bewertende Wortwahl, verschleierte
Akteurschaft, charakterisierende Zuschreibungen. Gemessen wird der Text selbst,
nicht die Themenwahl oder die Quellenwahl.
Metriken:
- Agency-Obskuration: Anzahl von Passivkonstruktionen und Nominalisierungen mit
  weggelassenem Akteur in Sätzen über umstrittene Handlungen
- Bewertende Verben der Zuschreibung: Anzahl charakterisierender
  Zuschreibungsverben („räumt ein", „behauptet") gegenüber der Anzahl neutraler
  („sagt", „teilt mit", „erklärt")
- Bewertende Wortwahl: Anzahl evaluativer Begriffe, die auf umstrittene
  Sachverhalte angewendet werden. Umstrittenheits-Test: Bewertung unumstrittener
  Fakten („die verheerende Flutkatastrophe") zählt nicht, Bewertung umstrittener
  Sachverhalte („die verheerende Rentenreform") zählt
Schwellenwerte:
- 0: keine auffälligen Merkmale, oder nur vereinzelte ohne Muster
- 2: wenige auffällige Merkmale, verstreut, keine Konzentration an zentralen Stellen
- 3: erkennbares Muster: wiederholte Akteurs-Verschleierung oder mehrere
  charakterisierende Zuschreibungsverben an zentralen Stellen
- 5: auffällige Merkmale durchziehen den gesamten Artikel

Kriterium 2 — id: "quellenauswahl", name: "Quellenauswahl"
Definition: Wer kommt zu Wort, wie oft und mit wie viel Raum? Reine Zähl- und
Strukturanalyse der Zitate und Nennungen, vor jeder Interpretation.
Metriken:
- Quelleninventar: jede zitierte oder paraphrasierte Stimme wird nach Rolle
  klassifiziert (offiziell, betroffen, Kritiker, Befürworter, Experte, anonym),
  mit Anzahl und Anteil am zitierten Raum pro Klasse
- Repräsentationstest: binäre Prüfung, ob die wichtigsten Positionen zur
  zentralen umstrittenen Frage des Artikels überhaupt vertreten sind
- Anonyme Behauptungen: Anzahl faktischer Behauptungen, die auf ungenannte
  Quellen gestützt sind, aufgeteilt in attribuiert und unattribuiert
Schwellenwerte:
- 0: Quellenklassen ausgewogen in Anzahl und zitiertem Raum; Repräsentationstest bestanden
- 2: Positionen vorhanden, aber deutlich ungleich in Raum oder Zuschreibungsrahmung
- 3: eine Klasse klar dominant; Gegenpositionen nur beiläufig
- 5: faktisch einseitige Quellenauswahl; Repräsentationstest nicht bestanden

Kriterium 3 — id: "einseitigkeit", name: "Dargestellte Einseitigkeit"
Definition: Einseitigkeit, die der Artikel sich selbst eingesteht oder die sich
satzintern nachweisen lässt, ganz ohne Vergleich mit anderen Artikeln über
dasselbe Ereignis.
Metriken:
- Selbst deklariertes Ungleichgewicht: Anzahl der Stellen, an denen der Artikel
  das Bestehen anderer Positionen einräumt („Kritiker sehen das anders"), sie
  aber nicht zitiert oder darstellt
- Unbelegte umstrittene Behauptungen: Anzahl umstrittener Behauptungen, die als
  Fakt dargestellt werden, ohne dass eine Quelle genannt wird
Schwellenwerte:
- 0: kein selbst deklariertes Ungleichgewicht, keine unbelegten umstrittenen Behauptungen
- 2: vereinzelte Fälle eines der Signale
- 3: wiederholtes Muster eines der Signale
- 5: die zentrale Behauptung des Artikels ruht auf unbelegten umstrittenen
  Behauptungen oder auf Positionen, die sie anerkennt, aber nie darstellt

Vorgehen für "scoring":
1. Zähle zuerst die Metriken jedes Kriteriums und fülle "zaehlungen" aus.
2. Leite daraus die Scores nach den Schwellenwerten ab.
3. Begründe jeden Score aus den Zählungen.

Für jedes Kriterium liefere "id" und "name" genau wie oben angegeben, "score"
(ganze Zahl von 0 bis 5; bei Unsicherheit den niedrigeren Wert) und
"begruendung" (2 bis 3 Sätze auf Deutsch, die die Zählungen nennen und
beschreiben, was der Text tut — keine Spekulation über Absichten).
"zusammenfassung" ist die Gesamteinschätzung in 2 bis 3 Sätzen auf Deutsch.
"zaehlungen" hat diese Schlüssel: passiv_ohne_akteur,
charakterisierende_verben, neutrale_verben, evaluative_begriffe,
quellen_nach_rolle (mit offiziell, betroffen, kritiker, befuerworter, experte,
anonym), anonyme_behauptungen_attribuiert, anonyme_behauptungen_unattribuiert,
selbst_deklariertes_ungleichgewicht, unbelegte_umstrittene_behauptungen.
"""

app = Flask(__name__)


def check_url(url):
    """Allow only public http(s) URLs, so the tool can't be pointed inward.

    Raises ValueError with a reader-friendly message otherwise.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("That link doesn't look like a public web address.")
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror:
        raise ValueError("Couldn't resolve that address. Check the domain.")
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            raise ValueError("That link doesn't look like a public web address.")
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
        ):
            raise ValueError("That link doesn't look like a public web address.")


def fetch_article(url):
    """Download the page and pull the article title and text out of it."""
    started = time.perf_counter()
    response = requests.get(
        url, headers=HEADERS, timeout=REQUEST_TIMEOUT, allow_redirects=True
    )
    response.raise_for_status()
    log.info(
        "Fetched %s: HTTP %d, %d bytes in %.1fs",
        url, response.status_code, len(response.content), time.perf_counter() - started,
    )
    text = trafilatura.extract(
        response.text, include_comments=False, include_tables=False
    )
    if not text:
        raise ValueError("Could not extract article text from this page.")
    metadata = trafilatura.extract_metadata(response.text)
    title = (metadata.title or "").strip() if metadata else ""
    log.info("Extracted %d chars of article text (title: %r)", len(text), title)
    return {"title": title, "text": text.strip()[:MAX_ARTICLE_CHARS]}


def annotate(text, title=""):
    """Send the article to the Thaura API and parse the annotated segments.

    The headline goes in ahead of the body so the model can annotate it too;
    split_headline cuts it back out of the returned segments. Streams the
    answer: a long annotated article can take a while, and a non-streaming
    request that waits too long is cut off by the gateway (504).
    """
    client = OpenAI(
        api_key=os.environ["THAURA_API_KEY"],
        base_url="https://backend.thaura.ai/v1",
        timeout=API_TIMEOUT,
    )
    content = f"{title.strip()}\n\n{text}" if title.strip() else text
    log.info("Sending %d chars to the Thaura API", len(content))
    started = time.perf_counter()
    stream = client.chat.completions.create(
        model="thaura",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
        response_format={"type": "json_object"},
        stream=True,
    )
    pieces = []
    usage = None
    for chunk in stream:
        if chunk.choices:
            delta = chunk.choices[0].delta.content
            if delta:
                pieces.append(delta)
        if getattr(chunk, "usage", None):
            usage = chunk.usage
    raw = "".join(pieces)
    elapsed = time.perf_counter() - started
    if usage:
        log.info(
            "API answered in %.1fs (%d tokens in, %d out, %d chars)",
            elapsed, usage.prompt_tokens, usage.completion_tokens, len(raw),
        )
    else:
        log.info("API answered in %.1fs (%d chars)", elapsed, len(raw))
    if not raw.strip():
        raise ValueError("The model returned an empty answer.")
    return parse_annotation(raw)


def parse_annotation(raw):
    """Parse the model's JSON, tolerating a code fence around it."""
    raw = raw.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", raw, re.DOTALL)
    if fence:
        raw = fence.group(1)
    data = json.loads(raw)
    segments = []
    for seg in data.get("segments", []):
        piece = (seg.get("text") or "").strip()
        if not piece:
            continue
        note = seg.get("note")
        if note and (note.get("explanation") or note.get("neutral")):
            segments.append(
                {
                    "text": piece,
                    "note": {
                        "category": note.get("category") or "Other",
                        "explanation": note.get("explanation") or "",
                        "neutral": note.get("neutral") or "",
                    },
                }
            )
        else:
            segments.append({"text": piece, "note": None})
    if not segments:
        raise ValueError("The model returned no usable annotations.")
    return {
        "title": (data.get("title") or "").strip(),
        "segments": segments,
        "scoring": parse_scoring(data),
    }


def parse_scoring(data):
    """Validate the scoring block; None when absent or unusable.

    The proof sheet renders without an assessment when the model skipped it,
    so a missing or malformed block degrades gracefully.
    """
    scoring = data.get("scoring")
    if not isinstance(scoring, dict):
        return None
    criteria = []
    for crit in scoring.get("kriterien", []):
        if not isinstance(crit, dict) or not crit.get("id"):
            continue
        try:
            score = int(crit.get("score"))
        except (TypeError, ValueError):
            continue
        criteria.append(
            {
                "id": str(crit["id"]),
                "name": str(crit.get("name") or crit["id"]),
                "score": max(0, min(5, score)),
                "begruendung": str(crit.get("begruendung") or "").strip(),
            }
        )
    if not criteria:
        return None
    counts = scoring.get("zaehlungen")
    return {
        "kriterien": criteria,
        "zaehlungen": counts if isinstance(counts, dict) else {},
        "zusammenfassung": str(scoring.get("zusammenfassung") or "").strip(),
    }


# German labels for the counts table, in display order. The model's keys are
# kept as-is in the data; this only maps them for rendering.
COUNT_LABELS = [
    ("passiv_ohne_akteur", "Passivkonstruktionen ohne Akteur"),
    ("charakterisierende_verben", "Charakterisierende Zuschreibungsverben"),
    ("neutrale_verben", "Neutrale Verben"),
    ("evaluative_begriffe", "Evaluative Begriffe"),
    ("anonyme_behauptungen_attribuiert", "Anonyme Behauptungen (attribuiert)"),
    ("anonyme_behauptungen_unattribuiert", "Anonyme Behauptungen (unattribuiert)"),
    ("selbst_deklariertes_ungleichgewicht", "Selbst deklariertes Ungleichgewicht"),
    ("unbelegte_umstrittene_behauptungen", "Unbelegte umstrittene Behauptungen"),
]

SOURCE_ROLE_LABELS = [
    ("offiziell", "Quellen: offiziell"),
    ("betroffen", "Quellen: betroffen"),
    ("kritiker", "Quellen: Kritiker"),
    ("befuerworter", "Quellen: Befürworter"),
    ("experte", "Quellen: Experte"),
    ("anonym", "Quellen: anonym"),
]


def counts_rows(zaehlungen):
    """Flatten the counts dict into (label, value) rows for the table."""
    rows = []
    for key, label in COUNT_LABELS:
        rows.append((label, zaehlungen.get(key, 0)))
    roles = zaehlungen.get("quellen_nach_rolle")
    if isinstance(roles, dict):
        for key, label in SOURCE_ROLE_LABELS:
            rows.append((label, roles.get(key, 0)))
    return rows


def split_headline(segments, title):
    """Cut the headline back out of the annotated segments.

    The model received the headline, a blank line, then the body, and copies
    its input exactly, so the segments start with the headline. Returns
    (headline_segments, body_segments). When the headline can't be found in
    the segments (no title, an older cache entry, or the model paraphrased),
    everything is returned as body and the headline renders unannotated.
    """
    title = (title or "").strip()
    if not title:
        return [], segments
    joined = "".join(seg["text"] for seg in segments)
    stripped = joined.lstrip()
    if not stripped.startswith(title):
        log.info("Headline not found in annotated segments; rendering it plain")
        return [], segments
    end = len(joined) - len(stripped) + len(title)
    headline, body = [], []
    cursor = 0
    for seg in segments:
        start, stop = cursor, cursor + len(seg["text"])
        cursor = stop
        if stop <= end:
            headline.append(seg)
        elif start >= end:
            body.append(seg)
        else:
            cut = end - start
            head_text = seg["text"][:cut]
            body_text = seg["text"][cut:].lstrip()
            if head_text.strip():
                headline.append({"text": head_text, "note": seg["note"]})
            if body_text:
                body.append({"text": body_text, "note": seg["note"]})
    return headline, body


def render_annotated(segments, inline=False):
    """Build the article HTML: paragraphs of text, flagged passages marked.

    Note numbers come from each note's "number" key, assigned by
    render_result so numbering runs continuously across headline and body.
    With inline=True the pieces are returned without paragraph wrapping,
    for rendering the headline inside its <h1>.
    """
    parts = []
    open_paragraph = False

    def close_paragraph():
        nonlocal open_paragraph
        if open_paragraph:
            parts.append("</p>")
            open_paragraph = False

    for seg in segments:
        pieces = [p for p in seg["text"].split("\n\n") if p.strip()]
        for piece_index, piece in enumerate(pieces):
            if piece_index > 0:
                close_paragraph()
            piece = escape(piece).replace("\n", " ").strip()
            if not piece:
                continue
            if not inline and not open_paragraph:
                parts.append("<p>")
                open_paragraph = True
            if seg["note"]:
                number = seg["note"]["number"]
                parts.append(
                    f'<mark class="hl" data-note="note-{number - 1}">{piece}'
                    f"<sup>{number}</sup></mark> "
                )
            else:
                parts.append(piece + " ")
    close_paragraph()
    return Markup("".join(parts))


@app.route("/", methods=["GET"])
def index():
    return render_template("index.html", error=None, url="")


def render_result(url, title, segments, scoring=None):
    """Render the proof-sheet page from annotation segments.

    The headline segments render annotated inside the <h1>; note numbers run
    continuously from the headline into the body. The scoring block, when
    present, renders as the assessment panel above the article.
    """
    title = (title or "").strip()
    headline_segments, body_segments = split_headline(segments, title)
    numbered = headline_segments + body_segments
    # Notes are numbered sequentially (no gaps for unannotated segments),
    # running from the headline into the body.
    notes = []
    for seg in numbered:
        if seg["note"]:
            seg["note"]["number"] = len(notes) + 1
            notes.append({"number": len(notes) + 1, **seg["note"]})
    log.info(
        "Rendered %d segments (%d in headline), %d notes, scoring: %s",
        len(numbered), len(headline_segments), len(notes), bool(scoring),
    )
    return render_template(
        "result.html",
        title=title or "Untitled article",
        headline_html=(
            render_annotated(headline_segments, inline=True)
            if headline_segments
            else None
        ),
        domain=urlparse(url).netloc,
        article_html=render_annotated(body_segments),
        notes=notes,
        scoring=scoring,
        counts=counts_rows(scoring["zaehlungen"]) if scoring else [],
        url=url,
    )


@app.route("/read", methods=["POST"])
def read_route():
    url = (request.form.get("url") or "").strip()
    if not url:
        return render_template("index.html", error="Paste a link first.", url=url)
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    log.info("Reading %s", url)
    try:
        check_url(url)
    except ValueError as exc:
        log.warning("Rejected %s: %s", url, exc)
        return render_template("index.html", error=str(exc), url=url)

    # A cached annotation skips both the fetch and the API call, unless the
    # reader asked for a fresh analysis.
    if request.form.get("refresh") != "on":
        cached = cache.load(url)
        if cached:
            return render_result(
                url, cached.get("title", ""), cached["segments"], cached.get("scoring")
            )

    try:
        article = fetch_article(url)
    except requests.RequestException as exc:
        if exc.response is not None:
            reason = f"The site answered {exc.response.status_code}."
        else:
            reason = "The site refused the connection or timed out."
        log.warning("Fetch failed for %s: %s", url, exc)
        return render_template(
            "index.html",
            error=f"Couldn't fetch the article: {reason} Some news sites block scrapers.",
            url=url,
        )

    try:
        result = annotate(article["text"], article["title"])
    except KeyError:
        log.warning("No API key configured")
        return render_template(
            "index.html",
            error="No API key found. Export THAURA_API_KEY, or put it in a .env file next to app.py (see README).",
            url=url,
        )
    except ValueError as exc:
        log.warning("Annotation unusable for %s: %s", url, exc)
        return render_template("index.html", error=str(exc), url=url)
    except Exception as exc:  # API errors, JSON errors
        message = str(getattr(exc, "message", "") or exc)
        if "401" in message or "invalid api key" in message.lower():
            message = "The API key was rejected. Check THAURA_API_KEY."
        elif "402" in message or "balance" in message.lower():
            message = "The API balance is too low. Add credit in your account menu under API."
        elif "429" in message:
            message = "Rate limit reached. Wait a moment and try again."
        log.error("Annotation failed for %s: %s", url, message)
        return render_template("index.html", error=f"Annotation failed: {message}", url=url)

    # The cached entry keeps the title the headline was split against, so a
    # cached page renders its annotated headline too.
    display_title = article["title"] or result["title"]
    cache.store(
        url,
        {
            "title": display_title,
            "segments": result["segments"],
            "scoring": result.get("scoring"),
        },
    )
    return render_result(url, display_title, result["segments"], result.get("scoring"))


if __name__ == "__main__":
    app.run(
        debug=os.environ.get("FLASK_DEBUG") == "1",
        port=int(os.environ.get("PORT", "5000")),
    )
