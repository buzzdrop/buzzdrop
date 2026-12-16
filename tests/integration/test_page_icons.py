"""Every page declares icons big enough for tile-style start pages (#534)."""
import json
import re

from flask import url_for


def test_page_links_every_icon_and_each_is_served(client):
    html = client.get(url_for('login')).get_data(as_text=True)
    hrefs = re.findall(r'<link rel="(?:icon|apple-touch-icon|manifest)"[^>]*href="([^"]+)"', html)

    assert any('apple-touch-icon' in h for h in hrefs)
    assert any(h.endswith('manifest.webmanifest') for h in hrefs)
    for href in hrefs:
        assert client.get(href).status_code == 200, href


def test_manifest_icons_exist(client):
    manifest = client.get(url_for('static', filename='manifest.webmanifest'))
    icons = json.loads(manifest.data)['icons']

    assert {'192x192', '512x512'} <= {i['sizes'] for i in icons}
    for icon in icons:
        assert client.get(url_for('static', filename=icon['src'])).status_code == 200
