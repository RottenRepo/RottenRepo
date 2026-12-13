#!/usr/bin/env python3
"""
Profile README card generator  (Python 3.8+, no external packages)

What it does
  1. Fetches your public repos from the GitHub API
  2. Merges them with overrides from config.json (description, buttons, files, order...)
  3. Draws one SVG card per repo into ./cards/
  4. Rewrites the section between <!--REPOS:START--> and <!--REPOS:END--> in README.md
  5. Optionally commits and pushes (--push)

Usage
  python generate_readme.py              # fetch + generate
  python generate_readme.py --push       # fetch + generate + git commit + git push
  python generate_readme.py --sample     # offline test with fake repos
  python generate_readme.py --dry-run    # print what would happen, write nothing

Optional: set GITHUB_TOKEN to avoid API rate limits (60/hour without one).
"""
import argparse
import html
import json
import os
import re
import subprocess
import sys
import textwrap
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
README_PATH = ROOT / "README.md"
CARDS_DIR = ROOT / "cards"
START, END = "<!--REPOS:START-->", "<!--REPOS:END-->"

LANG_COLORS = {
    "Python": "#3572A5", "JavaScript": "#f1e05a", "TypeScript": "#3178c6",
    "HTML": "#e34c26", "CSS": "#563d7c", "PHP": "#4F5D95", "Kotlin": "#A97BFF",
    "Java": "#b07219", "Shell": "#89e051", "SQL": "#e38c00", "PLpgSQL": "#336790",
    "Jupyter Notebook": "#DA5B0B", "C": "#555555", "C++": "#f34b7d", "Go": "#00ADD8",
    "Dart": "#00B4AB", "R": "#198CE7", "Scala": "#c22d40",
}

DEFAULT_THEME = {
    "bg": "#0d1117", "border": "#30363d", "title": "#58a6ff",
    "text": "#c9d1d9", "muted": "#8b949e", "accent1": "#1f6feb", "accent2": "#7ee787",
}

SAMPLE_REPOS = [
    {"name": "Hybrid-Web-Extraction-Architecture", "description": "sample", "html_url": "https://github.com/RottenRepo/Hybrid-Web-Extraction-Architecture",
     "homepage": "", "language": "Python", "stargazers_count": 3, "forks_count": 1, "fork": False,
     "archived": False, "pushed_at": "2026-12-01T10:00:00Z", "topics": ["fastapi", "postgresql", "etl"], "default_branch": "main"},
    {"name": "postgres-practice-android", "description": "Practice SQL on Postgres", "html_url": "https://github.com/RottenRepo/postgres-practice-android",
     "homepage": "", "language": "Kotlin", "stargazers_count": 1, "forks_count": 0, "fork": False,
     "archived": False, "pushed_at": "2026-11-20T10:00:00Z", "topics": ["sql"], "default_branch": "main"},
    {"name": "some-new-repo", "description": "A brand new repo with no config entry, auto-discovered", "html_url": "https://github.com/RottenRepo/some-new-repo",
     "homepage": "https://example.com", "language": "SQL", "stargazers_count": 0, "forks_count": 0, "fork": False,
     "archived": False, "pushed_at": "2026-12-10T10:00:00Z", "topics": [], "default_branch": "main"},
    {"name": "old-forked-thing", "description": "should be excluded", "html_url": "https://github.com/RottenRepo/old-forked-thing",
     "homepage": "", "language": "C", "stargazers_count": 0, "forks_count": 0, "fork": True,
     "archived": False, "pushed_at": "2025-01-01T10:00:00Z", "topics": [], "default_branch": "main"},
]


# ----------------------------------------------------------------- helpers
def load_config():
    if not CONFIG_PATH.exists():
        sys.exit("config.json not found next to generate_readme.py")
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def api_get(url, token=None):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "profile-readme-generator",
    })
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        sys.exit(f"GitHub API error {e.code}: {e.reason} ({url})")
    except urllib.error.URLError as e:
        sys.exit(f"Network error: {e.reason}")


def fetch_repos(user, token):
    repos, page = [], 1
    while True:
        url = f"https://api.github.com/users/{user}/repos?per_page=100&page={page}&type=owner&sort=pushed"
        data = api_get(url, token)
        repos += data
        if len(data) < 100:
            break
        page += 1
    return repos


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "card"


def fmt_date(iso):
    try:
        return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%b %Y")
    except Exception:
        return ""


def badge_url(label, color="1f6feb", logo=None):
    text = label.replace("-", "--").replace("_", "__").replace(" ", "_")
    url = f"https://img.shields.io/badge/{urllib.parse.quote(text, safe='_-')}-{color.lstrip('#')}?style=flat-square"
    if logo:
        url += f"&logo={urllib.parse.quote(logo)}&logoColor=white"
    return url


def wrap(text, width=54, max_lines=3):
    lines = textwrap.wrap(text, width=width) or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(". ")[: width - 1] + "…"
    return lines


# ----------------------------------------------------------------- items
def file_buttons(files, user, repo, branch):
    out = []
    for f in files or []:
        if isinstance(f, str):
            label, path = Path(f).name, f
        else:
            path = f["path"]
            label = f.get("label", Path(path).name)
        url = f"https://github.com/{user}/{repo}/blob/{branch}/{path}"
        out.append({"label": label, "url": url, "color": "8b949e", "logo": "readme" if path.lower().endswith(".md") else None})
    return out


def build_items(cfg, repos):
    user = cfg["username"]
    overrides = cfg.get("repos", {})
    items, found = [], set()

    for r in repos:
        name = r["name"]
        found.add(name)
        o = overrides.get(name, {})
        if o.get("hide"):
            continue
        if name not in overrides:
            if not cfg.get("auto_discover", True):
                continue
            if name in cfg.get("exclude_repos", []):
                continue
            if r.get("fork") and cfg.get("exclude_forks", True):
                continue
            if r.get("archived") and cfg.get("exclude_archived", True):
                continue

        buttons = []
        if o.get("default_buttons", True):
            buttons.append({"label": "Repo", "url": r["html_url"], "color": "1f6feb", "logo": "github"})
            if r.get("homepage"):
                buttons.append({"label": "Website", "url": r["homepage"], "color": "2ea043", "logo": "googlechrome"})
        buttons += o.get("buttons", [])
        buttons += file_buttons(o.get("files"), user, name, r.get("default_branch", "main"))

        items.append({
            "key": slugify(name),
            "title": o.get("title", name),
            "emoji": o.get("emoji", "📦"),
            "description": o.get("description") or r.get("description") or "",
            "url": o.get("url", r["html_url"]),
            "language": r.get("language"),
            "stars": r.get("stargazers_count", 0),
            "forks": r.get("forks_count", 0),
            "updated": fmt_date(r.get("pushed_at", "")),
            "pushed_raw": r.get("pushed_at", ""),
            "topics": (o.get("topics") or r.get("topics") or [])[:4],
            "buttons": buttons,
            "order": o.get("order"),
            "meta": None,
            "name": name,
        })

    for name in overrides:
        if name not in found and not overrides[name].get("hide"):
            print(f"  ! '{name}' is in config.json but not found as a public repo, skipped")

    # custom cards that are not GitHub repos (live demos, Play Store apps, etc.)
    for c in cfg.get("extra_cards", []):
        if c.get("hide"):
            continue
        items.append({
            "key": slugify(c["title"]),
            "title": c["title"],
            "emoji": c.get("emoji", "✨"),
            "description": c.get("description", ""),
            "url": c.get("url", "#"),
            "language": None, "stars": 0, "forks": 0, "updated": "", "pushed_raw": "",
            "topics": c.get("topics", [])[:4],
            "buttons": c.get("buttons", []),
            "order": c.get("order"),
            "meta": c.get("meta", ""),
            "name": c["title"],
        })
    return items


def sort_and_trim(items, cfg):
    mode = cfg.get("sort", "pushed")
    if mode == "stars":
        rest_key = lambda i: (-i["stars"], i["name"].lower())
    elif mode == "name":
        rest_key = lambda i: i["name"].lower()
    else:  # pushed
        rest_key = lambda i: i["pushed_raw"] or ""
    pinned = sorted([i for i in items if i["order"] is not None], key=lambda i: i["order"])
    rest = [i for i in items if i["order"] is None]
    rest.sort(key=rest_key, reverse=(mode == "pushed"))
    return (pinned + rest)[: cfg.get("max_cards", 8)]


# ----------------------------------------------------------------- rendering
def card_svg(item, theme):
    W, H = 420, 176
    e = html.escape
    t = theme
    title = item["title"] if len(item["title"]) <= 30 else item["title"][:29] + "…"
    desc_lines = wrap(item["description"] or "No description yet.", 54, 3)
    desc = "".join(
        f'<text x="24" y="{68 + i * 19}" font-size="13" fill="{t["text"]}">{e(l)}</text>'
        for i, l in enumerate(desc_lines)
    )
    topics = ""
    if item["topics"]:
        topics = f'<text x="24" y="132" font-size="11" fill="{t["muted"]}">{e("  ".join("#" + x for x in item["topics"]))}</text>'

    dot_color = LANG_COLORS.get(item["language"], t["accent2"]) if item["language"] else t["accent2"]
    if item["meta"] is not None:
        footer = (f'<circle cx="30" cy="152" r="5" fill="{dot_color}"/>'
                  f'<text x="42" y="156" font-size="12" fill="{t["muted"]}">{e(item["meta"])}</text>')
    else:
        lang = item["language"] or "Mixed"
        footer = (f'<circle cx="30" cy="152" r="5" fill="{dot_color}"/>'
                  f'<text x="42" y="156" font-size="12" fill="{t["muted"]}">{e(lang)}</text>'
                  f'<text x="150" y="156" font-size="12" fill="{t["muted"]}">★ {item["stars"]}</text>'
                  f'<text x="200" y="156" font-size="12" fill="{t["muted"]}">⑂ {item["forks"]}</text>')
        if item["updated"]:
            footer += f'<text x="396" y="156" font-size="11" text-anchor="end" fill="{t["muted"]}">Updated {e(item["updated"])}</text>'

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="'Segoe UI', Helvetica, Arial, sans-serif">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{t["accent1"]}"/><stop offset="1" stop-color="{t["accent2"]}"/>
    </linearGradient>
    <clipPath id="c"><rect width="{W}" height="{H}" rx="12"/></clipPath>
  </defs>
  <rect width="{W}" height="{H}" rx="12" fill="{t["bg"]}" stroke="{t["border"]}"/>
  <g clip-path="url(#c)"><rect width="{W}" height="4" fill="url(#g)"/></g>
  <text x="24" y="40" font-size="18" font-weight="700" fill="{t["title"]}">{e(item["emoji"])} {e(title)}</text>
  {desc}
  {topics}
  <line x1="24" y1="138" x2="396" y2="138" stroke="{t["border"]}" stroke-opacity="0.6" stroke-dasharray="3 4"/>
  {footer}
</svg>
'''


def buttons_html(buttons):
    parts = []
    for b in buttons:
        img = badge_url(b["label"], b.get("color", "1f6feb"), b.get("logo"))
        parts.append(f'<a href="{html.escape(b["url"])}"><img src="{img}" alt="{html.escape(b["label"])}"/></a>')
    return " ".join(parts)


def render_grid(items, cols):
    cols = max(1, cols)
    out = ["<table>"]
    for i in range(0, len(items), cols):
        out.append("<tr>")
        row = items[i:i + cols]
        for it in row:
            out.append(
                f'<td width="{100 // cols}%" align="center" valign="top">\n'
                f'<a href="{html.escape(it["url"])}"><img src="cards/{it["key"]}.svg" width="420" alt="{html.escape(it["title"])}"/></a><br/>\n'
                f'{buttons_html(it["buttons"])}\n<br/><br/>\n</td>'
            )
        for _ in range(cols - len(row)):
            out.append(f'<td width="{100 // cols}%"></td>')
        out.append("</tr>")
    out.append("</table>")
    return "\n".join(out)


def inject(text, block):
    pat = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
    if not pat.search(text):
        sys.exit(f"Markers not found in README.md. Add these two lines where you want the cards:\n{START}\n{END}")
    return pat.sub(lambda m: f"{START}\n{block}\n{END}", text)


def git_push(message):
    def run(*args):
        return subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    run("git", "add", "README.md", "cards")
    if run("git", "diff", "--cached", "--quiet").returncode == 0:
        print("Nothing changed, nothing to push.")
        return
    r = run("git", "commit", "-m", message)
    print(r.stdout.strip() or r.stderr.strip())
    r = run("git", "push")
    print(r.stdout.strip() or r.stderr.strip())
    if r.returncode != 0:
        sys.exit("git push failed (check your remote and login/token).")
    print("Pushed.")


# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Generate profile README repo cards")
    ap.add_argument("--push", action="store_true", help="git commit + push after generating")
    ap.add_argument("--sample", action="store_true", help="use fake repos (offline test)")
    ap.add_argument("--dry-run", action="store_true", help="show result, write nothing")
    ap.add_argument("-m", "--message", default="chore: refresh repo cards", help="commit message")
    args = ap.parse_args()

    cfg = load_config()
    theme = {**DEFAULT_THEME, **cfg.get("theme", {})}
    token = os.environ.get("GITHUB_TOKEN")

    print(f"Fetching repos for {cfg['username']} ..." if not args.sample else "Using sample repos ...")
    repos = SAMPLE_REPOS if args.sample else fetch_repos(cfg["username"], token)
    items = sort_and_trim(build_items(cfg, repos), cfg)
    print(f"Cards: {', '.join(i['title'] for i in items) or '(none)'}")

    block = render_grid(items, cfg.get("columns", 2))
    new_readme = inject(README_PATH.read_text(encoding="utf-8"), block)

    if args.dry_run:
        print("\n--- dry run, README block ---\n" + block)
        return

    CARDS_DIR.mkdir(exist_ok=True)
    keep = set()
    for it in items:
        (CARDS_DIR / f"{it['key']}.svg").write_text(card_svg(it, theme), encoding="utf-8")
        keep.add(f"{it['key']}.svg")
    for old in CARDS_DIR.glob("*.svg"):
        if old.name not in keep:
            old.unlink()
    README_PATH.write_text(new_readme, encoding="utf-8")
    print("README.md and cards/ updated.")

    if args.push:
        git_push(args.message)


if __name__ == "__main__":
    main()
