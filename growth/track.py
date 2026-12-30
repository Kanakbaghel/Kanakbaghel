"""Builds GROWTH.md and its charts (growth/img/*.svg) from GitHub, Kaggle and two CSV files."""
import base64, calendar, csv, glob, json, os, time, urllib.error, urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from html import escape

USER = os.getenv("GH_USER", "Kanakbaghel")
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime.now(IST)

def fetch(url, headers, body=None):
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)

def gql(query, **v):
    out = fetch("https://api.github.com/graphql", {"Authorization": "bearer " + os.environ["GH_TOKEN"]},
                json.dumps({"query": query, "variables": v}).encode())
    if out.get("errors"):
        raise RuntimeError(out["errors"])
    return out["data"]["user"]

def ist_date(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(IST).date()

def repositories():
    repos, cursor = [], None
    while True:
        page = gql("""query($u:String!,$c:String){user(login:$u){repositories(first:100,after:$c,privacy:PUBLIC,ownerAffiliations:OWNER,isFork:false){
          pageInfo{hasNextPage endCursor} nodes{name url createdAt languages(first:8){nodes{name}}}}}}""", u=USER, c=cursor)["repositories"]
        repos += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return repos
        cursor = page["pageInfo"]["endCursor"]

def kaggle():
    user, key = os.getenv("KAGGLE_USERNAME"), os.getenv("KAGGLE_KEY")
    if not (user and key):
        return []
    auth = {"Authorization": "Basic " + base64.b64encode(f"{user}:{key}".encode()).decode()}
    items = []
    for kind, path, field in [("Kaggle dataset", "datasets", "lastUpdated"), ("Kaggle notebook", "kernels", "lastRunTime")]:
        try:
            for x in fetch(f"https://www.kaggle.com/api/v1/{path}/list?user={user}", auth):
                if x.get(field):
                    items.append((ist_date(x[field]), kind, x.get("title", "Untitled")))
        except Exception as e:
            print(f"Kaggle {path} skipped: {e}")
    return items

def read_date(text):
    for fmt in ("%Y-%m-%d", "%d %b %Y", "%b %Y"):
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            pass
    return None

def rows(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))

def search(url, headers):
    """One search request; waits and retries when GitHub rate-limits it."""
    for attempt in range(6):
        time.sleep(2.5)
        try:
            return fetch(url, headers)
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429):
                raise
            reset = int(e.headers.get("x-ratelimit-reset") or 0) - time.time()
            wait = int(e.headers.get("retry-after") or 0) or (reset if e.headers.get("x-ratelimit-remaining") == "0" else 60 * (attempt + 1))
            print(f"Rate limited, waiting {max(wait, 5):.0f}s: {e.read()[:200]}", flush=True)
            time.sleep(max(wait, 5) + 2)
    raise RuntimeError("GitHub search stayed rate limited")

def commit_log():
    """Every public commit authored by USER, including ones in other people's repos."""
    headers = {"Authorization": "bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json", "User-Agent": "growth-tracker"}
    found = {}

    def collect(start, end):
        for page in range(1, 11):
            data = search(f"https://api.github.com/search/commits?q=author:{USER}+author-date:{start}..{end}&per_page=100&page={page}", headers)
            if page == 1 and data["total_count"] > 1000 and start < end:  # search returns at most 1000: split the range
                mid = start + (end - start) // 2
                collect(start, mid)
                collect(mid + timedelta(days=1), end)
                return
            for c in data["items"]:
                repo = c["repository"]["full_name"]
                if repo.lower() != f"{USER}/{USER}".lower():
                    found[c["sha"]] = (ist_date(c["commit"]["author"]["date"]), "commit", repo,
                                       c["commit"]["message"].split("\n")[0][:120], c["html_url"])
            if len(data["items"]) < 100:
                return

    for y in range(2022, NOW.year + 1):
        collect(date(y, 1, 1), date(y, 12, 31))
    return list(found.values())

def pull_requests():
    out, cursor = [], None
    while True:
        page = gql("""query($u:String!,$c:String){user(login:$u){pullRequests(first:100,after:$c){pageInfo{hasNextPage endCursor}
          nodes{title url createdAt repository{nameWithOwner isPrivate}}}}}""", u=USER, c=cursor)["pullRequests"]
        out += [(ist_date(p["createdAt"]), "pr", p["repository"]["nameWithOwner"], p["title"], p["url"])
                for p in page["nodes"] if not p["repository"]["isPrivate"]]
        if not page["pageInfo"]["hasNextPage"]:
            return out
        cursor = page["pageInfo"]["endCursor"]

def collect():
    items = [{"d": str(d), "t": t, "r": r, "x": x, "u": u} for d, t, r, x, u in commit_log() + pull_requests()]
    for r in repositories():
        items.append({"d": str(ist_date(r["createdAt"])), "t": "project", "x": r["name"], "u": r["url"],
                      "l": [l["name"] for l in r["languages"]["nodes"]]})
    for c in rows("growth/certifications.csv"):
        d = read_date(c.get("Finished On") or c.get("Started On") or "")
        items.append({"d": str(d) if d else "", "t": "cert", "x": f"{c['Name']} ({c.get('Authority', '')})", "u": c.get("Url", "")})
    for c in rows("growth/learning-log.csv"):
        d = read_date(c.get("date", ""))
        if d:
            items.append({"d": str(d), "t": "log", "x": c.get("title", "") + (f" · {c['skill']}" if c.get("skill") else "")})
    items += [{"d": str(d), "t": "kaggle", "x": f"{kind}: {t}"} for d, kind, t in kaggle()]
    return items

BG, PANEL, LINE, TEXT, MUTED, ACCENT = "#0d1117", "#161b22", "#30363d", "#e6edf3", "#8b949e", "#2dd4bf"
SHADES = [PANEL, "#134e4a", "#0f766e", "#14b8a6", "#5eead4"]
MONTHS = [calendar.month_abbr[m] for m in range(1, 13)]
KIND = {"commit": "Commit", "pr": "Pull request", "project": "New project", "cert": "Certificate", "log": "Learned", "kaggle": "Kaggle"}

def text(x, y, value, size=12, fill=TEXT, weight=400, anchor="start"):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" text-anchor="{anchor}">{escape(str(value))}</text>'

def rect(x, y, w, h, fill, r=3):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}"/>'

def save(name, height, parts):
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="840" height="{height}" viewBox="0 0 840 {height}" font-family="Segoe UI,Helvetica,Arial,sans-serif">',
           f'<rect x=".5" y=".5" width="839" height="{height - 1}" rx="12" fill="{BG}" stroke="{LINE}"/>'] + parts + ["</svg>"]
    open(f"growth/img/{name}.svg", "w", encoding="utf-8").write("\n".join(svg))
    return f'<img src="growth/img/{name}.svg" width="840" alt="{name}">'

def shade(n, top):
    return SHADES[0] if not n else SHADES[min(4, 1 + int(3.99 * (n / top) ** .5))]

def streak(days):
    best = run = 0
    last = None
    for d in sorted(days):
        day = date.fromisoformat(d)
        run = run + 1 if last and day - last == timedelta(days=1) else 1
        best, last = max(best, run), day
    return best

def overview(items, per_day):
    stats = [(sum(i["t"] == "commit" for i in items), "Commits"), (sum(i["t"] == "project" for i in items), "Projects"),
             (sum(i["t"] == "pr" for i in items), "Pull requests"), (sum(i["t"] == "cert" for i in items), "Certificates"),
             (len(per_day), "Active days"), (streak(per_day), "Best streak (days)")]
    p = [text(28, 38, "Growth overview", 18, weight=600)]
    for n, (value, label) in enumerate(stats):
        x = 28 + n * 132
        p += [rect(x, 56, 122, 70, PANEL, 8), text(x + 14, 90, value, 26, ACCENT, 700), text(x + 14, 112, label, 11, MUTED)]
    first = {}
    for i in sorted((i for i in items if i["t"] == "project"), key=lambda i: i["d"]):
        for lang in i.get("l", []):
            first.setdefault(lang, i["d"])
    p.append(text(28, 160, "When each skill first showed up on GitHub", 13, weight=600))
    for n, (lang, d) in enumerate(sorted(first.items(), key=lambda kv: kv[1])):
        x, y = 28 + (n % 3) * 265, 186 + (n // 3) * 26
        p += [rect(x, y - 9, 8, 8, ACCENT, 4), text(x + 16, y, lang), text(x + 240, y, datetime.strptime(d, "%Y-%m-%d").strftime("%b %Y"), 11, MUTED, anchor="end")]
    return save("overview", 196 + 26 * ((len(first) + 2) // 3), p)

AREAS = {"Business": "#f59e0b", "Data": "#2dd4bf", "ML and AI": "#a78bfa", "Building": "#60a5fa"}

def skill_growth():
    """Cumulative skills per quarter, from growth/skills.csv."""
    skills = sorted((read_date(r["date"]), r["skill"], r["area"]) for r in rows("growth/skills.csv") if read_date(r.get("date", "")))
    if not skills:
        return ""
    quarter = lambda d: d.year * 4 + (d.month - 1) // 3
    quarters = list(range(2025 * 4, quarter(NOW) + 1))
    areas = list(AREAS) + sorted({a for _, _, a in skills} - set(AREAS))
    step = 784 / len(quarters)
    unit = 220 / len(skills)
    p = [text(28, 36, "My growth: skills I have added over time", 18, weight=600),
         text(28, 56, f"{len(skills)} skills so far · each column is everything I knew by that quarter", 11, MUTED)]
    for n, area in enumerate(areas):
        p += [rect(28 + n * 130, 72, 10, 10, AREAS.get(area, MUTED)), text(44 + n * 130, 81, area, 11)]
    for n, q in enumerate(quarters):
        x, y = 28 + n * step, 320
        for area in areas:
            h = unit * sum(1 for d, _, a in skills if a == area and quarter(d) <= q)
            y -= h
            p.append(rect(round(x + 3, 1), round(y, 1), round(step - 6, 1), round(h, 1), AREAS.get(area, MUTED), 0))
        total = sum(quarter(d) <= q for d, _, _ in skills)
        p.append(text(round(x + step / 2), round(y) - 6, total, 11, weight=600, anchor="middle"))
        p.append(text(round(x + step / 2), 338, f"Q{q % 4 + 1}", 10, MUTED, anchor="middle"))
        if n == 0 or q % 4 == 0:
            p.append(text(round(x + step / 2), 354, q // 4, 11, anchor="middle"))
    y = 392
    for year in sorted({max(d.year, 2024) for d, _, _ in skills}, reverse=True):
        new = [(name, area) for d, name, area in skills if max(d.year, 2024) == year]
        p.append(text(28, y, f"New in {year}" if year >= 2025 else "Before 2025", 13, ACCENT, 700))
        for n, (name, area) in enumerate(new):
            cx, cy = 140 + (n % 3) * 232, y + (n // 3) * 22
            p += [rect(cx, cy - 8, 8, 8, AREAS.get(area, MUTED), 4), text(cx + 15, cy, name, 12)]
        y += 22 * ((len(new) + 2) // 3) + 16
    return save("growth", y, p)

def year_chart(year, mine, per_day, top):
    p = [text(28, 34, f"{year} at a glance", 15, weight=600)]
    start = date(year, 1, 1)
    offset = start.weekday()
    for n in range((date(year + 1, 1, 1) - start).days):
        d = start + timedelta(days=n)
        week, wd = divmod(n + offset, 7)
        p.append(rect(36 + week * 14.5, 66 + wd * 14.5, 11.5, 11.5, shade(per_day.get(str(d), 0), top), 2))
        if d.day == 1:
            p.append(text(36 + week * 14.5, 58, MONTHS[d.month - 1], 10, MUTED))
    months = [sum(n for d, n in per_day.items() if d.startswith(f"{year}-{m:02d}")) for m in range(1, 13)]
    p.append(text(28, 200, "Activity by month", 13, weight=600))
    for m, n in enumerate(months):
        x, h = 36 + m * 34, round(90 * n / max(months + [1]))
        p += [rect(x, 310 - h, 22, max(h, 1), ACCENT if n else LINE), text(x + 11, 326, MONTHS[m], 10, MUTED, anchor="middle"),
              text(x + 11, 304 - h, n or "", 10, anchor="middle")]
    p.append(text(480, 200, "Where the work went", 13, weight=600))
    repos = Counter(i["r"].split("/")[-1] for i in mine if i["t"] in ("commit", "pr")).most_common(5)
    for n, (name, count) in enumerate(repos):
        y = 224 + n * 22
        p += [text(480, y, name[:24], 11), rect(650, y - 9, round(130 * count / repos[0][1]), 10, "#0f766e"), text(812, y, count, 11, MUTED, anchor="end")]
    return save(f"year-{year}", 344, p)

def month_chart(year, month, per_day, top):
    p = [text(28, 34, f"{calendar.month_name[month]} {year}", 15, weight=600)]
    p += [text(28 + n * 113 + 53, 58, name, 11, MUTED, anchor="middle") for n, name in enumerate(calendar.day_abbr)]
    weeks = calendar.monthcalendar(year, month)
    for w, week in enumerate(weeks):
        for wd, day in enumerate(week):
            if not day:
                continue
            x, y, n = 28 + wd * 113, 68 + w * 46, per_day.get(f"{year}-{month:02d}-{day:02d}", 0)
            colour = shade(n, top)
            ink = BG if colour in SHADES[3:] else TEXT
            p += [rect(x, y, 107, 40, colour, 6), text(x + 10, y + 17, day, 11, ink)]
            if n:
                p.append(text(x + 97, y + 31, n, 15, ink, 700, "end"))
    return save(f"month-{year}-{month:02d}", 80 + 46 * len(weeks), p)

def line(i):
    label = md(i["x"])
    if i.get("u"):
        label = f'<a href="{escape(i["u"])}">{label}</a>'
    repo = f'<code>{md(i["r"].split("/")[-1])}</code> ' if i.get("r") else ""
    return f'<li><b>{KIND[i["t"]]}</b> {repo}{label}</li>'

def md(value):
    return escape(str(value), quote=False).replace("|", "&#124;").replace("[", "&#91;").replace("*", "&#42;").replace("`", "'")

def build(items):
    os.makedirs("growth/img", exist_ok=True)
    for old in glob.glob("growth/img/*.svg"):
        os.remove(old)
    dated = [i for i in items if i["d"]]
    per_day = Counter(i["d"] for i in dated)
    top = sorted(per_day.values())[int(len(per_day) * .95)] if per_day else 1
    by_day = defaultdict(list)
    for i in dated:
        by_day[i["d"]].append(i)
    out = ["# My Growth Journey", "", f"<sub>Last updated {NOW:%d %b %Y} · Click a year, then a month, then a date.</sub>", "",
           overview(items, per_day), "", skill_growth(), ""]
    years = sorted({int(d[:4]) for d in per_day}, reverse=True)
    for year in years:
        mine = [i for i in dated if i["d"].startswith(str(year))]
        out += [f"<details{' open' if year == years[0] else ''}>", f"<summary><h2>{year}</h2></summary>", "",
                year_chart(year, mine, per_day, top), ""]
        for month in range(12, 0, -1):
            key = f"{year}-{month:02d}"
            days = sorted((d for d in by_day if d.startswith(key)), reverse=True)
            if not days:
                continue
            out += ["<details>", f"<summary><b>{calendar.month_name[month]}</b> · {sum(per_day[d] for d in days)} entries on {len(days)} days</summary>", "",
                    month_chart(year, month, per_day, top), "", "<blockquote>"]
            for d in days:
                entries = sorted(by_day[d], key=lambda i: i["t"] == "commit")
                out += ["<details>", f"<summary>{date.fromisoformat(d):%d %b, %a} ({len(entries)})</summary>", "<ul>"]
                out += [line(i) for i in entries[:20]]
                if len(entries) > 20:
                    out.append(f"<li>and {len(entries) - 20} more</li>")
                out += ["</ul>", "</details>"]
            out += ["</blockquote>", "", "</details>"]
        out += ["", "</details>", ""]
    undated = [i for i in items if not i["d"]]
    if undated:
        out += ["### Certificates without a date", "", "<ul>"] + [line(i) for i in undated] + ["</ul>"]
    open("GROWTH.md", "w", encoding="utf-8").write("\n".join(out) + "\n")

if __name__ == "__main__":
    build(collect())
