import contextlib
import io
import json
import sys
import threading
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import scan_content as s  # noqa: E402

TODAY = date(2026, 6, 1)


def checks(page):
    return [(x["level"], x["check"]) for x in s.scan(page, TODAY)]


def html(body):
    return s.read_html("x.html", f"<html><body>{body}</body></html>")


class Fixtures(unittest.TestCase):
    def test_stale_page(self):
        page = s.read_target(str(HERE / "fixtures/stale.html"))
        found = checks(page)
        for expected in (("high", "old year in title"), ("high", "old year in heading"),
                         ("medium", "old year in a current claim"), ("low", "old year mentioned"),
                         ("medium", "statistic without a source link"), ("medium", "empty heading"),
                         ("low", "short section"), ("medium", "update dates disagree")):
            self.assertIn(expected, found)
        self.assertNotIn("2019", json.dumps(s.scan(page, TODAY)))  # navigation is ignored

    def test_fresh_page_is_kept(self):
        page = s.read_target(str(HERE / "fixtures/fresh.md"))
        self.assertEqual(s.scan(page, TODAY), [])
        self.assertEqual(s.priority([]), "keep")

    def test_cli(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = s.main([str(HERE / "fixtures"), "--today", "2026-06-01", "--format", "json"])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual([p["priority"] for p in data["pages"]], ["high", "keep"])
        self.assertIn("links were not checked", data["notes"][0])


class Rules(unittest.TestCase):
    def test_history_is_only_a_low_signal(self):
        found = checks(html("<p>The bridge opened in 1998.</p>"))
        self.assertIn(("low", "old year mentioned"), found)
        self.assertNotIn(("medium", "old year in a current claim"), found)

    def test_numbers_that_are_not_years(self):
        for text in ("It costs $2019 today", "about 2,015 people", "model 2019/20", "current part 12019"):
            self.assertFalse([c for c in checks(html(f"<p>{text}</p>")) if "year" in c[1]], text)

    def test_sourced_statistic(self):
        body = '<p>Sales grew 12% (<a href="https://example.com/r">report</a>).</p>'
        self.assertNotIn(("medium", "statistic without a source link"), checks(html(body)))

    def test_image_heading_is_not_empty(self):
        self.assertNotIn(("medium", "empty heading"), checks(html('<h2><img src="a.png" alt="A"></h2>')))

    def test_dates(self):
        for text in ("2026-03-04", "March 4, 2026", "4 Mar 2026", "4th March 2026"):
            self.assertEqual(s.parse_date(text), date(2026, 3, 4), text)
        self.assertIsNone(s.parse_date("February 31, 2026"))

    def test_markdown(self):
        page = s.read_markdown("x.md", "# T\n\n```\nnow 2019\n```\n\nSee\n[a](https://a.example/) and "
                                       "![i](https://a.example/i.png) <https://b.example/>\n")
        self.assertEqual([b["kind"] for b in page.blocks], ["h1", "text"])
        self.assertEqual(page.blocks[1]["links"], [("https://a.example/", 8), ("https://b.example/", 8)])


class Links(unittest.TestCase):
    def test_statuses(self):
        codes = {"/ok": 200, "/dead": 404, "/moved": 301, "/busy": 429}

        class Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(405 if self.path == "/nohead" else codes.get(self.path, 200))
                if self.path == "/moved":
                    self.send_header("Location", "/ok")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                self.send_response(codes.get(self.path, 200))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            page = html("<p>" + "".join(f'<a href="{p}">x</a>' for p in (*codes, "/nohead")) + "</p>")
            found = s.LinkChecker(0, 50).check(page, f"http://127.0.0.1:{server.server_port}/")
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual([(f["level"], f["check"]) for f in found], [
            ("high", "dead link"), ("low", "redirected link"), ("low", "link could not be verified")])


if __name__ == "__main__":
    unittest.main()
