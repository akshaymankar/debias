"""Bias Reader: paste an article link, get the article back in a clean reading view.

Flask app. Fetches the page, extracts the article text and title, and
redisplay it. (Annotation of biased language via the Thaura API is planned
as a next step; the layout already reserves the margin column for it.)
"""

import ipaddress
import os
import socket
from html import escape
from urllib.parse import urlparse

import requests
import trafilatura
from dotenv import load_dotenv
from flask import Flask, render_template, request
from markupsafe import Markup

load_dotenv()
# When run from an installed wrapper, also look for .env next to app.py.
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

MAX_ARTICLE_CHARS = 20_000
REQUEST_TIMEOUT = 25

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BiasReader/1.0; +local media-literacy tool)"
}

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
    response = requests.get(
        url, headers=HEADERS, timeout=REQUEST_TIMEOUT, allow_redirects=True
    )
    response.raise_for_status()
    text = trafilatura.extract(
        response.text, include_comments=False, include_tables=False
    )
    if not text:
        raise ValueError("Could not extract article text from this page.")
    metadata = trafilatura.extract_metadata(response.text)
    title = (metadata.title or "").strip() if metadata else ""
    return {"title": title, "text": text.strip()[:MAX_ARTICLE_CHARS]}


def render_article(text):
    """Build the article HTML: one paragraph per block of the extracted text."""
    parts = []
    for block in text.split("\n\n"):
        block = escape(block).replace("\n", " ").strip()
        if block:
            parts.append(f"<p>{block}</p>")
    return Markup("".join(parts))


@app.route("/", methods=["GET"])
def index():
    return render_template("index.html", error=None, url="")


@app.route("/read", methods=["POST"])
def read_route():
    url = (request.form.get("url") or "").strip()
    if not url:
        return render_template("index.html", error="Paste a link first.", url=url)
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        check_url(url)
        article = fetch_article(url)
    except ValueError as exc:
        return render_template("index.html", error=str(exc), url=url)
    except requests.RequestException as exc:
        if exc.response is not None:
            reason = f"The site answered {exc.response.status_code}."
        else:
            reason = "The site refused the connection or timed out."
        return render_template(
            "index.html",
            error=f"Couldn't fetch the article: {reason} Some news sites block scrapers.",
            url=url,
        )

    return render_template(
        "result.html",
        title=article["title"] or "Untitled article",
        domain=urlparse(url).netloc,
        article_html=render_article(article["text"]),
        url=url,
    )


if __name__ == "__main__":
    app.run(
        debug=os.environ.get("FLASK_DEBUG") == "1",
        port=int(os.environ.get("PORT", "5000")),
    )
