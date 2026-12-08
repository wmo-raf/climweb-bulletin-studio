"""The public page of a bulletin: what it adds around the html the studio rendered.

The html stays the document alone, as the studio rendered it; the page slips ClimWeb's
share buttons and the PDF button in right under the header that opens it - where a
reader sees them without scrolling past the bulletin. So the html is cut there, on
the server: no script moves anything once the page shows.
"""
from html.parser import HTMLParser

# elements without end tag, as the sanitizer writes them (`<img ...>`)
VOID = {"area", "br", "col", "embed", "hr", "img", "input", "source", "track", "wbr"}


class _Done(Exception):
    pass


class _Header(HTMLParser):
    """Where the header that opens the html ends: (line, column) of its end tag."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.end = None

    def handle_starttag(self, tag, attrs):
        if self.depth == 0 and not (tag == "div" and "bs-header" in (dict(attrs).get("class") or "").split()):
            raise _Done  # the html opens with something else
        if tag not in VOID:
            self.depth += 1

    def handle_startendtag(self, tag, attrs):
        if self.depth == 0:
            raise _Done

    def handle_endtag(self, tag):
        if self.depth == 0:
            raise _Done
        self.depth -= 1
        if self.depth == 0:
            self.end = self.getpos()
            raise _Done

    def handle_data(self, data):
        if self.depth == 0 and data.strip():
            raise _Done


def split_header(html):
    """The header that opens the html, and the rest; ("", html) when it opens with
    something else (a flash, a bulletin without header). The html is the sanitizer's
    (views._read_body): well formed, every element closed."""
    parser = _Header()
    try:
        parser.feed(html)
        parser.close()
    except _Done:
        pass
    if parser.end is None:
        return "", html
    line, column = parser.end  # counted in "\n", as HTMLParser does
    offset = sum(len(text) + 1 for text in html.split("\n")[:line - 1]) + column
    end = html.index(">", offset) + 1
    return html[:end], html[end:]
