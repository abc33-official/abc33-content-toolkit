#!/usr/bin/env python3
"""Find measurable signs of ageing in articles (HTML or Markdown).

Usage:
  scan_content.py ./articles
  scan_content.py https://example.com/post --check-links
  scan_content.py post.md --today 2026-06-01 --format json

The scan lists signals, not verdicts: an old year may be history rather than stale.
Files are never modified. Exit codes: 0 scanned, 2 a target could not be read.
Standard library only. Python 3.9+.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

USER_AGENT = "Mozilla/5.0 (compatible; content-refresh/0.1)"
MAX_BYTES = 10 * 1024 * 1024
THIN_WORDS = 40
STALE_DAYS = 548  # about 18 months
LEVELS = ("high", "medium", "low")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "source", "track", "wbr"}
SKIP = {"script", "style", "template", "noscript", "nav", "footer", "aside", "svg", "form"}
BLOCK = {"p", "li", "td", "th", "blockquote", "figcaption", "dd", "dt", "div", "section", "article",
         "main", "body", "header", "table", "ul", "ol", "tr"}

MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
MONTHS["sept"] = 9
_MONTH = "(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"
DATE_PATTERNS = (
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})"), "ymd"),
    (re.compile(rf"\b{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I), "mdy"),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH},?\s+(\d{{4}})\b", re.I), "dmy"),
)
YEAR = re.compile(r"(?<![\d.,/$€£-])(?:19|20)\d{2}(?![\d/%]|[.,]\d|-\d)")
FRESH = re.compile(r"\b(currently|current|latest|newest|now|today|right now|this year|as of|up to date|"
                   r"upcoming|recent|recently|so far|best|top|new for|starting at|costs?|priced?)\b", re.I)
UPDATED = re.compile(r"\b(updated|last modified|modified on|last reviewed|reviewed on)\b", re.I)
STAT = re.compile(r"\d(?:[\d.,]*\d)?\s*(?:%|percent\b|(?:thousand|million|billion|trillion)\b)|"
                  r"\b(?:one|two|three|four|nine) (?:in|out of) (?:three|four|five|ten)\b|"
                  r"\b(?:studies|research|surveys?|a study|experts)\s+(?:shows?|found|finds?|suggests?|say)\b", re.I)


def parse_date(text):
    """First date in the text, by position."""
    found = []
    for pattern, order in DATE_PATTERNS:
        for m in pattern.finditer(str(text)):
            a, b, c = m.groups()
            try:
                if order == "ymd":
                    value = date(int(a), int(b), int(c))
                elif order == "mdy":
                    value = date(int(c), MONTHS[a.lower()], int(b))
                else:
                    value = date(int(c), MONTHS[b.lower()], int(a))
            except ValueError:
                continue
            found.append((m.start(), value))
            break
    return min(found)[1] if found else None


class Page:
    def __init__(self, target):
        self.target, self.title = target, ""
        self.blocks = []  # {"kind": "h1".."h6" or "text", "line", "text", "links"}
        self.published = self.modified = None

    def add(self, kind, line, text, links):
        text = " ".join(text.split())
        if text or kind != "text":
            self.blocks.append({"kind": kind, "line": line, "text": text, "links": links})


class HtmlReader(HTMLParser):
    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.page, self.stack = page, []
        self.kind, self.line, self.text, self.links, self.image = "text", 1, [], [], False
        self.in_title, self.ld = False, None

    def flush(self, kind="text"):
        if not (self.kind != "text" and self.image and not "".join(self.text).strip()):
            self.page.add(self.kind, self.line, "".join(self.text), self.links)
        self.kind, self.line, self.text, self.links, self.image = kind, self.getpos()[0], [], [], False

    def skipping(self):
        return any(self.stack)

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "script" and a.get("type", "").lower().startswith("application/ld+json"):
            self.ld = []
        if tag == "title" and not self.page.title and not self.skipping():
            self.in_title = True
        if tag == "meta":
            name = (a.get("property") or a.get("name", "")).lower()
            if name == "article:modified_time" and not self.page.modified:
                self.page.modified = parse_date(a.get("content", ""))
            elif name == "article:published_time" and not self.page.published:
                self.page.published = parse_date(a.get("content", ""))
        if tag == "img":
            self.image = True
        if tag not in VOID:
            if not self.skipping():
                if re.fullmatch(r"h[1-6]", tag):
                    self.flush(tag)
                elif tag in BLOCK:
                    self.flush()
            self.stack.append(tag in SKIP or "hidden" in a)
            self._tags.append(tag)
        elif tag in ("br", "hr"):
            self.text.append(" ")
        if tag == "a" and a.get("href") and not self.skipping():
            self.links.append((a["href"].strip(), self.getpos()[0]))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "script" and self.ld is not None:
            read_ld_dates("".join(self.ld), self.page)
            self.ld = None
        if tag in self._tags:
            if not self.skipping() and (tag in BLOCK or re.fullmatch(r"h[1-6]", tag)):
                self.flush()
            at = len(self._tags) - 1 - self._tags[::-1].index(tag)
            del self._tags[at:], self.stack[at:]

    def handle_data(self, data):
        if self.ld is not None:
            self.ld.append(data)
        elif self.in_title:
            self.page.title += data
        elif not self.skipping():
            self.text.append(data)

    def reset(self):
        super().reset()
        self._tags = []


def read_ld_dates(raw, page):
    try:
        stack = [json.loads(raw)]
    except (json.JSONDecodeError, RecursionError):
        return
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            page.modified = page.modified or parse_date(item.get("dateModified", ""))
            page.published = page.published or parse_date(item.get("datePublished", ""))
            stack += item.values()
        elif isinstance(item, list):
            stack += item


def read_html(target, text):
    page = Page(target)
    reader = HtmlReader(page)
    reader.feed(text)
    reader.close()
    reader.flush()
    page.title = " ".join(page.title.split())
    return page


def read_markdown(target, text):
    page, lines = Page(target), text.splitlines()
    start = 0
    if lines and lines[0].strip() == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
        if end:
            start = end + 1
            for line in lines[1:end]:
                key, _, value = line.partition(":")
                key, value = key.strip().lower(), value.strip().strip("\"'")
                if key == "title":
                    page.title = value
                elif key in ("date", "published", "publishdate"):
                    page.published = parse_date(value)
                elif key in ("updated", "lastmod", "modified", "last_modified_at"):
                    page.modified = parse_date(value)
    buffer, first, fence = [], 0, None

    def flush():
        if buffer:
            raw = "\n".join(buffer)
            links = [(m.group(1) or m.group(2), first + raw[:m.start()].count("\n")) for m in re.finditer(
                r"(?<!!)\[[^\]]*\]\(<?([^)\s>]+)[^)]*\)|(?<!\()<(https?://[^>\s]+)>", raw)]
            plain = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", raw)
            plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", plain)
            page.add("text", first, re.sub(r"[*_`]|^\s*(?:[-+>]|\d+\.)\s+", "", plain, flags=re.M), links)
            buffer.clear()

    for number, line in enumerate(lines[start:], start + 1):
        mark = re.match(r"\s*(```|~~~)", line)
        if fence:
            fence = None if mark and mark.group(1) == fence else fence
            continue
        if mark:
            flush()
            fence = mark.group(1)
            continue
        heading = re.match(r"(#{1,6})(?:\s+(.*?))?\s*#*\s*$", line)
        if heading:
            flush()
            page.add(f"h{len(heading.group(1))}", number, heading.group(2) or "", [])
        elif not line.strip():
            flush()
        else:
            if re.match(r"\s*(?:[-*+]|\d+\.)\s+", line):
                flush()
            if not buffer:
                first = number
            buffer.append(line)
    flush()
    return page


def scan(page, today):
    signals = []

    def add(level, check, line, detail):
        signals.append({"level": level, "check": check, "line": line, "detail": detail})

    def old_years(text):
        return sorted({y for y in map(int, YEAR.findall(text)) if y < today.year})

    if old_years(page.title):
        add("high", "old year in title", None, page.title)
    for block in page.blocks:
        text, line = block["text"], block["line"]
        short = text if len(text) <= 160 else text[:157] + "..."
        if block["kind"] != "text":
            if not text:
                add("medium", "empty heading", line, f"<{block['kind']}> has no text")
            elif old_years(text):
                add("high" if block["kind"] == "h1" else "medium", "old year in heading", line, short)
            continue
        if UPDATED.search(text) and len(text) < 120:
            continue  # handled as a visible update date below
        if old_years(text):
            fresh = any(FRESH.search(s) and old_years(s) for s in re.split(r"(?<=[.!?])\s+", text))
            add("medium" if fresh else "low",
                "old year in a current claim" if fresh else "old year mentioned", line, short)
        if STAT.search(text) and not any(re.match(r"https?://", u) for u, _ in block["links"]):
            add("medium", "statistic without a source link", line, short)

    heads = [i for i, b in enumerate(page.blocks) if b["kind"] != "text"]
    for n, i in enumerate(heads):
        head = page.blocks[i]
        end = heads[n + 1] if n + 1 < len(heads) else len(page.blocks)
        has_child = end < len(page.blocks) and page.blocks[end]["kind"] > head["kind"]
        words = sum(len(b["text"].split()) for b in page.blocks[i + 1:end])
        if head["text"] and head["kind"] != "h1" and not has_child and words < THIN_WORDS:
            add("low", "short section", head["line"], f"{head['text'][:80]!r} has {words} words")

    visible = next(((parse_date(b["text"]), b["line"]) for b in page.blocks
                    if UPDATED.search(b["text"]) and len(b["text"]) < 120 and parse_date(b["text"])), None)
    if visible and page.modified and visible[0] != page.modified:
        add("medium", "update dates disagree", visible[1], f"page shows {visible[0]}, metadata says {page.modified}")
    if page.modified and page.published and page.modified < page.published:
        add("medium", "modified before published", None, f"{page.modified} is before {page.published}")
    newest = max(filter(None, (page.modified, page.published, visible and visible[0])), default=None)
    if newest is None:
        add("low", "no date found", None, "no published or updated date on the page or in metadata")
    elif newest > today:
        add("medium", "date in the future", None, str(newest))
    elif (today - newest).days > STALE_DAYS:
        add("low", "not updated recently", None, f"last date is {newest}, {(today - newest).days} days ago")
    return signals


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LinkChecker:
    def __init__(self, delay, limit):
        self.delay, self.limit, self.cache, self.skipped = delay, limit, {}, 0
        self.opener = urllib.request.build_opener(NoRedirect)

    def status(self, url):
        if url not in self.cache:
            if len(self.cache) >= self.limit:
                self.skipped += 1
                return None
            if self.cache:
                time.sleep(self.delay)
            result = self.request(url, "HEAD")
            if result[0] not in (200, 301, 302, 303, 307, 308):
                result = self.request(url, "GET")  # some servers reject HEAD
            self.cache[url] = result
        return self.cache[url]

    def request(self, url, method):
        try:
            req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
            with self.opener.open(req, timeout=15) as r:
                return r.status, None
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.headers.get("Location")
        except (OSError, ValueError) as exc:
            return None, str(exc) or type(exc).__name__

    def check(self, page, base):
        signals, seen = [], set()
        for block in page.blocks:
            for href, line in block["links"]:
                url = urljoin(base, href) if base else href
                url = url.split("#")[0]
                if not re.match(r"https?://", url) or url in seen:
                    continue
                seen.add(url)
                result = self.status(url)
                if result is None:
                    continue
                code, extra = result
                if code in (404, 410):
                    signals.append(("high", "dead link", line, f"{url} returns {code}"))
                elif code in (301, 308):
                    signals.append(("low", "redirected link", line, f"{url} -> {urljoin(url, extra or '')}"))
                elif code is None or code >= 400:
                    signals.append(("low", "link could not be verified", line,
                                    f"{url}: {code or extra}; open it in a browser before removing it"))
        return [dict(zip(("level", "check", "line", "detail"), s)) for s in signals]


def read_target(target):
    if re.match(r"https?://", target):
        request = urllib.request.Request(target, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as r:
            raw, charset = r.read(MAX_BYTES), r.headers.get_content_charset()
    else:
        raw, charset = Path(target).read_bytes(), None
    if not charset:
        match = re.search(rb"charset=[\"']?([\w-]+)", raw[:4096], re.I)
        charset = match.group(1).decode() if match else "utf-8-sig"
    try:
        text = raw.decode(charset, "replace")
    except LookupError:
        text = raw.decode("utf-8", "replace")
    markdown = Path(urlsplit(target).path if "://" in target else target).suffix.lower() in (".md", ".markdown")
    return (read_markdown if markdown else read_html)(target, text)


def expand(target):
    if not re.match(r"https?://", target) and Path(target).is_dir():
        return sorted(str(p) for p in Path(target).rglob("*")
                      if p.suffix.lower() in (".html", ".htm", ".md", ".markdown"))
    return [target]


def priority(signals):
    levels = {s["level"] for s in signals}
    return next((lv for lv in LEVELS if lv in levels), "keep")


def to_markdown(results, today, notes):
    lines = ["# Content scan", "", f"Reference date: {today}. Signals need a human or Claude to judge them.", "",
             "| Priority | Page | High | Medium | Low |", "|---|---|---|---|---|"]
    for r in results:
        counts = [sum(s["level"] == lv for s in r["signals"]) for lv in LEVELS]
        lines.append(f"| {r['priority']} | {r['target']} | {counts[0]} | {counts[1]} | {counts[2]} |")
    for r in results:
        if r["signals"]:
            lines += ["", f"## {r['target']}", "", "| Level | Signal | Line | Detail |", "|---|---|---|---|"]
            for s in sorted(r["signals"], key=lambda s: (LEVELS.index(s["level"]), s["line"] or 0)):
                detail = s["detail"].replace("|", "\\|")
                lines.append(f"| {s['level']} | {s['check']} | {s['line'] or '-'} | {detail} |")
    return "\n".join(lines + ([""] + [f"Note: {n}" for n in notes] if notes else [])) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Find measurable signs of ageing in articles.")
    ap.add_argument("targets", nargs="+", help="URL, HTML/Markdown file, or folder")
    ap.add_argument("--check-links", action="store_true", help="request every link found in the text")
    ap.add_argument("--base-url", help="resolves relative links in local files")
    ap.add_argument("--link-limit", type=int, default=200, help="maximum links to request")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between link requests")
    ap.add_argument("--today", type=date.fromisoformat, default=date.today(), help="reference date, YYYY-MM-DD")
    ap.add_argument("--format", choices=("markdown", "json"), default="markdown")
    ap.add_argument("--out", help="write to this file instead of the terminal")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    targets = [t for target in args.targets for t in expand(target)]
    if not targets:
        print("No HTML or Markdown files found.", file=sys.stderr)
        return 2
    checker = LinkChecker(args.delay, args.link_limit) if args.check_links else None
    results, notes, failed = [], [], False
    for target in targets:
        try:
            page = read_target(target)
        except (OSError, ValueError) as exc:
            print(f"error: {target}: {exc}", file=sys.stderr)
            notes.append(f"{target} could not be read: {exc}")
            failed = True
            continue
        signals = scan(page, args.today)
        if checker:
            signals += checker.check(page, target if "://" in target else args.base_url)
        results.append({"target": target, "title": page.title, "priority": priority(signals), "signals": signals})
    if not checker:
        notes.append("links were not checked (run with --check-links)")
    elif checker.skipped:
        notes.append(f"{checker.skipped} links were not checked (--link-limit)")
    results.sort(key=lambda r: (*LEVELS, "keep").index(r["priority"]))
    if args.format == "json":
        output = json.dumps({"today": str(args.today), "notes": notes, "pages": results},
                            indent=2, ensure_ascii=False) + "\n"
    else:
        output = to_markdown(results, args.today, notes)
    if args.out:
        Path(args.out).write_text(output, encoding="utf-8")
        print(f"{len(results)} pages scanned. Report: {args.out}")
    else:
        print(output, end="")
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
