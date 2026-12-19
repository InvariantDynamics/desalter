"""Cut Sheet console: packaged, self-contained, and token-bound."""
from desalter.lab.server import page


def test_cut_sheet_is_self_contained_and_tokenized():
    html = page('cut_sheet.html', 'tok-123').decode()
    assert 'tok-123' in html
    assert '__COMMAND_TOKEN__' not in html
    # No remote assets: the page must work inside the loopback lab's CSP.
    # (The SVG namespace URI is not a network reference.)
    assert '<script src=' not in html
    assert '<link rel="stylesheet"' not in html
    assert 'src="http' not in html and 'href="http' not in html
    assert 'fetch(' in html


def test_cut_sheet_talks_only_to_the_lab_api():
    html = page('cut_sheet.html', 't').decode()
    assert "'/api/state'" in html
    assert "'/api/command'" in html
    assert 'X-Lab-Token' in html


def test_existing_console_still_renders():
    html = page('console.html', 'abc').decode()
    assert 'abc' in html
    assert '__COMMAND_TOKEN__' not in html
