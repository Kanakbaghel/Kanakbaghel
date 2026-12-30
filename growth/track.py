"""Builds GROWTH.md and growth/card.svg from GitHub, Kaggle and two CSV files."""
import base64, csv, json, os, time, urllib.error, urllib.request
from collections import defaultdict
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

def github():
    repos, cursor = [], None
    while True:
        page = gql("""query($u:String!,$c:String){user(login:$u){repositories(first:100,after:$c,privacy:PUBLIC,ownerAffiliations:OWNER,isFork:false){
          pageInfo{hasNextPage endCursor} nodes{name url createdAt languages(first:8){nodes{name}} repositoryTopics(first:10){nodes{topic{name}}}}}}}""",
                   u=USER, c=cursor)["repositories"]
        repos += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    joined = int(gql("query($u:String!){user(login:$u){createdAt}}", u=USER)["createdAt"][:4])
    days, work = {}, defaultdict(lambda: defaultdict(int))  # work[date][repo] = commits
    for y in range(joined, NOW.year + 1):
        c = gql("""query($u:String!,$f:DateTime!,$t:DateTime!){user(login:$u){contributionsCollection(from:$f,to:$t){
          contributionCalendar{weeks{contributionDays{date contributionCount}}}
          commitContributionsByRepository(maxRepositories:100){repository{name isPrivate} contributions(first:100){nodes{occurredAt commitCount}}}}}}""",
                u=USER, f=f"{y}-01-01T00:00:00Z", t=f"{y}-12-31T23:59:59Z")["contributionsCollection"]
        for w in c["contributionCalendar"]["weeks"]:
            for d in w["contributionDays"]:
                if d["contributionCount"]:
                    days[d["date"]] = d["contributionCount"]
        for r in c["commitContributionsByRepository"]:
            if r["repository"]["isPrivate"]:
                continue
            for n in r["contributions"]["nodes"]:
                work[n["occurredAt"][:10]][r["repository"]["name"]] += n["commitCount"]
    return repos, days, work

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

def md(text):
    return escape(str(text), quote=False).replace("|", "/").replace("[", "(").replace("]", ")")

def build(repos, days, work, kag):
    events, seen, undated = [], set(), []  # events: (date, icon, text, type)
    for r in sorted(repos, key=lambda r: r["createdAt"]):
        d = ist_date(r["createdAt"])
        events.append((d, "🚀", f"New project: [{md(r['name'])}]({r['url']})", "project"))
        skills = [l["name"] for l in r["languages"]["nodes"]] + [t["topic"]["name"] for t in r["repositoryTopics"]["nodes"]]
        for s in skills:
            if s.lower() not in seen:
                seen.add(s.lower())
                events.append((d, "🌱", f"First time on GitHub: **{md(s)}**", "skill"))
    for c in rows("growth/certifications.csv"):
        name = md(c.get("Name", ""))
        d = read_date(c.get("Finished On") or c.get("Started On") or "")
        if d:
            events.append((d, "🏅", f"Certificate: {name} ({md(c.get('Authority', ''))})", "cert"))
        elif name:
            undated.append(name)
    for c in rows("growth/learning-log.csv"):
        d = read_date(c.get("date", ""))
        if d:
            skill = f" · skill: **{md(c['skill'])}**" if c.get("skill") else ""
            events.append((d, "📝", md(c.get("title", "")) + skill, "log"))
    events += [(d, "📊", f"{kind}: {md(t)}", "kaggle") for d, kind, t in kag]

    months = defaultdict(list)
    for e in events:
        months[e[0].strftime("%Y-%m")].append(e)
    active = defaultdict(int)
    for d, n in days.items():
        active[d[:7]] += n
    out = ["# 🌱 My Growth Journey", "", f"Last updated: {NOW:%d %b %Y}", "", "![Growth card](growth/card.svg)", "",
           "## Year by year", "", "| Year | Projects | New skills | Certificates | Contributions | Active days |", "|---|---|---|---|---|---|"]
    years = sorted({k[:4] for k in list(months) + list(active)}, reverse=True)
    count = lambda y, t: sum(1 for e in events if str(e[0].year) == y and e[3] == t)
    for y in years:
        out.append(f"| {y} | {count(y, 'project')} | {count(y, 'skill')} | {count(y, 'cert')} | "
                   f"{sum(n for d, n in days.items() if d[:4] == y)} | {sum(1 for d in days if d[:4] == y)} |")
    last12 = [f"{(NOW.year * 12 + NOW.month - 1 - i) // 12}-{(NOW.month - 1 - i) % 12 + 1:02d}" for i in range(11, -1, -1)]
    labels = ", ".join(f'"{datetime.strptime(m, "%Y-%m"):%b %y}"' for m in last12)
    out += ["", "## Last 12 months", "", "```mermaid", "xychart-beta", '  title "Contributions per month"',
            f"  x-axis [{labels}]", '  y-axis "Contributions"', f"  bar [{', '.join(str(active[m]) for m in last12)}]", "```",
            "", "## Month by month"]
    for m in sorted(set(months) | {d[:7] for d in days}, reverse=True):
        out += ["", f"### {datetime.strptime(m, '%Y-%m'):%B %Y}", ""]
        out += [f"- {icon} **{d:%d %b}** · {text}" for d, icon, text, _ in sorted(months[m], key=lambda e: e[0])]
        daily = sorted(d for d in set(days) | set(work) if d[:7] == m)
        if daily:
            out += ["", f"<details><summary>Day by day ({active[m]} contributions)</summary>", ""]
            for d in daily:
                what = ", ".join(f"{md(r)} ({n})" for r, n in sorted(work.get(d, {}).items())) or "other activity"
                out.append(f"- **{datetime.strptime(d, '%Y-%m-%d'):%d %b}**: {what}")
            out += ["", "</details>"]
    if undated:
        out += ["", "## Certificates without a date", ""] + [f"- {n}" for n in undated]

    stats = [(len(repos), "projects"), (len(seen), "skills tried"), (sum(e[3] == "cert" for e in events) + len(undated), "certificates"), (len(days), "active days")]
    top = max([active[m] for m in last12] + [1])
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="760" height="300" font-family="Segoe UI,Arial" text-anchor="middle">',
           '<rect width="760" height="300" rx="16" fill="#0f172a"/>', '<text x="380" y="34" fill="#e2e8f0" font-size="18" font-weight="bold">Growth Journey</text>']
    for i, (v, label) in enumerate(stats):
        x = 95 + i * 190
        svg += [f'<text x="{x}" y="88" fill="#5eead4" font-size="34" font-weight="bold">{v}</text>', f'<text x="{x}" y="108" fill="#94a3b8" font-size="12">{escape(label)}</text>']
    pts = [(45 + i * 61, 250 - round(active[m] / top * 100)) for i, m in enumerate(last12)]
    svg.append(f'<polyline fill="none" stroke="#a78bfa" stroke-width="3" points="{" ".join(f"{x},{y}" for x, y in pts)}"/>')
    for (x, y), m in zip(pts, last12):
        svg += [f'<circle cx="{x}" cy="{y}" r="5" fill="#5eead4"/>', f'<text x="{x}" y="{y - 10}" fill="#e2e8f0" font-size="10">{active[m]}</text>',
                f'<text x="{x}" y="276" fill="#94a3b8" font-size="11">{datetime.strptime(m, "%Y-%m"):%b}</text>']
    return "\n".join(out) + "\n", "\n".join(svg + ["</svg>"])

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

def dataset(repos, commits, kag):
    items = [{"d": str(d), "t": t, "r": r, "x": x, "u": u} for d, t, r, x, u in commits]
    for r in repos:
        d = str(ist_date(r["createdAt"]))
        langs = ", ".join(l["name"] for l in r["languages"]["nodes"])
        items.append({"d": d, "t": "project", "x": r["name"] + (f" ({langs})" if langs else ""), "u": r["url"]})
    for c in rows("growth/certifications.csv"):
        d = read_date(c.get("Finished On") or c.get("Started On") or "")
        if d:
            items.append({"d": str(d), "t": "cert", "x": f"{c['Name']} ({c.get('Authority', '')})", "u": c.get("Url", "")})
    for c in rows("growth/learning-log.csv"):
        d = read_date(c.get("date", ""))
        if d:
            items.append({"d": str(d), "t": "log", "x": c.get("title", "") + (f" · skill: {c['skill']}" if c.get("skill") else "")})
    items += [{"d": str(d), "t": "kaggle", "x": f"{kind}: {t}"} for d, kind, t in kag]
    return {"updated": f"{NOW:%d %b %Y}", "items": sorted(items, key=lambda i: i["d"])}

if __name__ == "__main__":
    repos, days, work = github()
    kag = kaggle()
    _, card = build(repos, days, work, kag)
    data = dataset(repos, commit_log() + pull_requests(), kag)
    json.dump(data, open("growth/data.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    open("growth/card.svg", "w", encoding="utf-8").write(card)
    open("GROWTH.md", "w", encoding="utf-8").write(
        f"# 🌱 My Growth Journey\n\nLast updated: {data['updated']}\n\n"
        f"[![Growth card](growth/card.svg)](https://{USER.lower()}.github.io/{USER}/growth/)\n\n"
        f"**[Open the interactive dashboard →](https://{USER.lower()}.github.io/{USER}/growth/)**\n")
