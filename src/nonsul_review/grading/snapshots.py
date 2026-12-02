"""Freeze an instructor-selected source before any answer from that exam is graded."""

from datetime import date
from hashlib import sha256
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.words = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if self.hidden and tag in {"script", "style", "noscript"}:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.words.append(data)


def fetch(url):
    req = Request(url, headers={"User-Agent": "NonsulGrader/1.0 instructor source verification"})
    with urlopen(req, timeout=30) as r:
        if urlsplit(r.geturl()).scheme != "https":
            raise ValueError("source must remain on HTTPS")
        data = r.read(8_000_001)
        if len(data) > 8_000_000:
            raise ValueError("source exceeds 8 MB")
        return (
            data,
            r.headers.get_content_type(),
            r.headers.get_content_charset() or "utf-8",
            r.geturl(),
        )


def snapshot(records, cutoff, fetch_fn=fetch):
    as_of = date.fromisoformat(cutoff)
    if not isinstance(records, list) or not records:
        raise ValueError("provide at least one instructor-selected source")
    output = []
    for record in records:
        url = record["url"]
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("use an HTTPS public source URL")
        if date.fromisoformat(record["published"]) > as_of:
            raise ValueError("source is newer than this exam's cutoff")
        excerpt = " ".join(record["excerpt"].split())
        if not excerpt:
            raise ValueError("excerpt is empty")
        data, kind, encoding, final_url = fetch_fn(url)
        if kind in {"text/html", "application/xhtml+xml"}:
            parser = VisibleText()
            parser.feed(data.decode(encoding))
            plain = " ".join(parser.words)
        elif kind == "text/plain":
            plain = data.decode(encoding)
        elif kind == "application/pdf":
            import fitz

            with fitz.open(stream=data, filetype="pdf") as document:
                plain = " ".join(page.get_text(sort=True) for page in document)
        else:
            raise ValueError("source must be HTML, PDF or plain text")
        if excerpt not in " ".join(plain.split()):
            raise ValueError("quoted passage was not found in the downloaded public source")
        output.append(
            {
                "url": final_url,
                "published": record["published"],
                "excerpt": excerpt,
                "retrieved": date.today().isoformat(),
                "as_of": cutoff,
                "document_sha256": sha256(data).hexdigest(),
            }
        )
    return output
