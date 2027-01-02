"""Where an element sits on a rendered page, for the tests that check placement."""
from html.parser import HTMLParser


class Ancestors(HTMLParser):
    """Records the tags enclosing the first element matching each probe."""

    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'source', 'track', 'wbr'}

    def __init__(self, probes):
        super().__init__()
        self.probes = probes  # name -> predicate(tag, attrs)
        self.found = {}
        self._stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for name, matches in self.probes.items():
            if name not in self.found and matches(tag, attrs):
                self.found[name] = list(self._stack)
        if tag not in self.VOID:
            self._stack.append(tag)

    def handle_endtag(self, tag):
        if tag not in self.VOID and self._stack:
            self._stack.pop()
