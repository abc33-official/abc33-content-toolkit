# ABC33 Content Toolkit

ABC33 Content Toolkit helps writers and site owners keep old articles accurate. It gives [Claude Code](https://claude.com/claude-code) a careful editing routine: find what has aged, look up what changed, and propose the fix with a source.

## The skill: content-refresh

Point [`content-refresh`](content-refresh/SKILL.md) at a post or a folder of posts. It works in three steps:

1. **Scan.** A small Python script looks for old years, conflicting update dates, numbers without sources, thin sections, empty headings and dead links.
2. **Judge.** Claude reads each article and separates what is out of date from what is simply history.
3. **Propose.** You get a report with the current text, the suggested text, the reason and the source. Nothing in your files changes until you agree.

## Getting started

You need Claude Code and Python 3.9 or newer. No Python packages are required.

```
/plugin marketplace add GITHUB_OWNER/abc33-content-toolkit
/plugin install abc33-content-toolkit@abc33-content-toolkit
```

A local folder path also works in the first command.

Then try one of these:

- "Which posts in ./blog should I update first?"
- "Refresh this article, and show me the sources before changing anything"
- "Find dead links and old statistics in my Markdown files"

## What a scan looks like

From the [sample article](content-refresh/tests/fixtures/stale.html) in this repository, with 1 June 2026 as the reference date:

| Level | Signal | Line | Detail |
|---|---|---|---|
| high | old year in title | - | Best Budget Laptops for 2023 |
| medium | update dates disagree | 7 | page shows 2023-03-03, metadata says 2026-05-20 |
| medium | old year in a current claim | 8 | As of 2023, the cheapest model we recommend starts at 399 dollars. |
| medium | statistic without a source link | 11 | About 72% of buyers say battery life matters most. |
| low | old year mentioned | 9 | The first laptop with this chip was released in 2016. |

The last row shows why the judging step matters: 2016 is a historical fact, so it stays.

You can run the scan on its own:

```bash
python content-refresh/scripts/scan_content.py ./blog --check-links --out scan.md
```

## Editorial promises

- New facts come with a source that was opened, or they are marked `needs source`.
- A new year in the title requires new checking in the article.
- The update date moves only when the content does.
- Good articles are marked "keep".

## Known limits

- Text patterns and written-out dates are English. ISO dates work in any language.
- Pages built with JavaScript need to be saved as rendered HTML first.
- Some sites block automated link checks. Those links are listed as unverified, not dead.

## Development

```bash
python -m unittest discover -s content-refresh/tests
```

## Maintained by

ABC33. Issues and pull requests are welcome, especially date formats or phrases the scanner misses.

License: [MIT](LICENSE)
