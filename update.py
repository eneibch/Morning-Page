"""Refreshes data.json once a day. Standard library only.
If a source fails, its section keeps the previous data and the page says so."""
import html, json, os, re, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from itertools import zip_longest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UA = "Mozilla/5.0 (personal morning page)"
TZ = ZoneInfo("America/Chicago")
PROBLEMS = []        # saved in data.json so a bad run can be diagnosed
ESPN = "https://site.api.espn.com/apis/site/v2/sports/{}/teams/{}/schedule"


def note(what, e):
    line = f"{what}: {type(e).__name__} {str(e)[:120]}"
    print(line)
    PROBLEMS.append(line)


def get(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=120 if data else 25) as r:
        return r.read()


def get_json(url, **kw):
    return json.loads(get(url, **kw))


# ---------- weather ----------
def sky(code):
    if code == 0: return "clear", "Clear"
    if code in (1, 2): return "partly", "Partly cloudy"
    if code == 3: return "cloudy", "Cloudy"
    if code in (45, 48): return "cloudy", "Fog"
    if code in (71, 73, 75, 77, 85, 86): return "snow", "Snow"
    if code >= 95: return "rain", "Thunderstorms"
    return "rain", "Rain"


def clock(t):
    return t.strftime("%-I:%M %p") if t.minute else t.strftime("%-I %p")


def compass(deg):
    return ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[round(deg / 45) % 8]


def wet_times(hours, threshold=30):
    """hours: [(datetime, chance, snow)]. Describes when rain or snow is likely."""
    runs = []
    for t, chance, snow in hours:
        if chance < threshold:
            continue
        if runs and t - runs[-1]["end"] <= timedelta(hours=1):        # joins gaps of up to an hour
            runs[-1].update(end=t + timedelta(hours=1), peak=max(runs[-1]["peak"], chance), snow=runs[-1]["snow"] or snow > 0)
        else:
            runs.append({"start": t, "end": t + timedelta(hours=1), "peak": chance, "snow": snow > 0})
    if not runs:
        return "No rain or snow expected"
    runs = sorted(sorted(runs, key=lambda r: -r["peak"])[:2], key=lambda r: r["start"])
    return "; ".join(f"{r['peak']}% chance of {'snow' if r['snow'] else 'rain'}, {clock(r['start'])} to {clock(r['end'])}" for r in runs)


def parse_weather(j, place, now=None):
    d, h, days = j["daily"], j["hourly"], []
    at = [datetime.fromisoformat(t) for t in h["time"]]
    now = (now or datetime.now(TZ)).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    chance = [c or 0 for c in h["precipitation_probability"]]
    for i, date in enumerate(d["time"][:3]):
        start = datetime.fromisoformat(date) + timedelta(hours=6)     # each day runs 6 a.m. to 6 a.m.
        idx = [k for k, t in enumerate(at) if start <= t < start + timedelta(hours=24)]
        ahead = [k for k in idx if at[k] >= now]
        parts = []
        for n, label in enumerate(("Morning", "Afternoon", "Evening", "Overnight")):
            ks = [k for k in idx[n * 6:n * 6 + 6] if at[k] >= now]
            if ks:
                temps = [h["temperature_2m"][k] for k in ks]
                parts.append({"label": label, "temp": min(temps) if n == 3 else max(temps), "rain": max(chance[k] for k in ks)})
        rain, snow = sum(h["precipitation"][k] or 0 for k in ahead), sum(h["snowfall"][k] or 0 for k in ahead)
        daytime = [h["weather_code"][k] for k in ahead if 7 <= at[k].hour < 20] or [d["weather_code"][i]]
        kind, text = sky(max(set(daytime), key=daytime.count))        # the sky for most of the day
        hum = [h["relative_humidity_2m"][k] for k in idx if h["relative_humidity_2m"][k] is not None]
        days.append({
            "date": date, "hi": d["temperature_2m_max"][i], "lo": d["temperature_2m_min"][i], "kind": kind, "text": text,
            "wet": wet_times([(at[k], chance[k], h["snowfall"][k] or 0) for k in ahead]),
            "amount": f"{snow:.1f} in of snow" if snow >= .1 else f"{rain:.2f} in" if rain >= .01 else "",
            "feels": f"{d['apparent_temperature_max'][i]:.0f}° high, {d['apparent_temperature_min'][i]:.0f}° low",
            "wind": f"Up to {d['wind_speed_10m_max'][i]:.0f} mph from the {compass(d['wind_direction_10m_dominant'][i])}",
            "gust": f"Up to {d['wind_gusts_10m_max'][i]:.0f} mph",
            "humidity": f"About {sum(hum) / len(hum):.0f}%" if hum else "",
            "sun": ", ".join(clock(datetime.fromisoformat(d[k][i])) for k in ("sunrise", "sunset")), "parts": parts})
    return {"place": place, "now": j["current"]["temperature_2m"], "days": days}


def weather(c):
    q = urllib.parse.urlencode({"latitude": c["lat"], "longitude": c["lon"], "timezone": str(TZ), "forecast_days": 4,
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch", "current": "temperature_2m",
        "hourly": "weather_code,temperature_2m,relative_humidity_2m,precipitation_probability,precipitation,snowfall",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,apparent_temperature_min,"
                 "wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,sunrise,sunset"})
    return parse_weather(get_json("https://api.open-meteo.com/v1/forecast?" + q), c["place"])


# ---------- teams ----------
def parse_games(j, team_id):
    done, ahead = [], []
    for e in j.get("events", []):
        comp = e["competitions"][0]
        us = next(t for t in comp["competitors"] if str(t["team"]["id"]) == str(team_id))
        them = next(t for t in comp["competitors"] if t is not us)
        g = {"start": e["date"], "home": us["homeAway"] == "home", "opp": them["team"]["displayName"]}
        status = comp["status"]["type"]
        if status.get("completed"):
            if "score" in us and "score" in them:
                done.append({**g, "us": int(us["score"]["value"]), "them": int(them["score"]["value"])})
        elif status.get("state") != "post":
            g["tv"] = ", ".join(b["media"]["shortName"] for b in comp.get("broadcasts", []) if b.get("media"))
            g["timeTBD"] = comp.get("timeValid") is False
            ahead.append(g)
    return done, ahead


def games(t):
    url = ESPN.format(t["espn"], t["id"])
    j = get_json(url)
    done, ahead = parse_games(j, t["id"])
    for extra in ("?seasontype=3",) if "football" in t["espn"] else ():   # playoffs and bowls
        try:
            d, a = parse_games(get_json(url + extra), t["id"])
            done += d; ahead += a
        except Exception as e:
            note("No postseason data: " + t["name"], e)
    key = lambda g: g["start"]
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%MZ")
    ahead = [g for g in ahead if g["start"] >= cutoff]
    return {"record": j.get("team", {}).get("recordSummary", ""),
            "last": max(done, key=key, default=None), "next": min(ahead, key=key, default=None)}


def short_title(t):
    t = re.sub(r"\s+(Game\s+)?(Pres\.|Presented) by .*$", "", t, flags=re.I)
    m = re.match(r"College Football Playoff (First Round|Quarterfinal|Semifinal)s?\b(?: at (?:the )?(.+))?", t, re.I)
    if m:
        return f"{m[2]} (playoff {m[1].lower()})" if m[2] else f"Playoff {m[1].lower()}"
    return t


def parse_big_games(j, words, now):
    """Playoffs, bowls and championships in the next five days, by the name ESPN gives them."""
    out = []
    for e in j.get("events", []):
        comp = e["competitions"][0]
        title = next((n["headline"] for n in comp.get("notes", []) if n.get("headline")), "")
        start = datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
        if comp["status"]["type"].get("state") == "post" or not any(w in title.lower() for w in words):
            continue
        if not now - timedelta(hours=5) < start < now + timedelta(days=5):
            continue
        side = {t["homeAway"]: t["team"].get("shortDisplayName") or t["team"]["displayName"] for t in comp["competitors"]}
        out.append({"title": short_title(title), "what": f"{side['away']} vs. {side['home']}", "start": e["date"],
                    "tv": ", ".join(dict.fromkeys(n for b in comp.get("broadcasts", []) for n in b.get("names", []))),
                    "timeTBD": comp.get("timeValid") is False})
    return out


def big_games(cfg, now):
    out, answered = [], 0
    for l in cfg["leagues"]:
        try:
            j = get_json(f"https://site.api.espn.com/apis/site/v2/sports/{l['espn']}/scoreboard")
            out += parse_big_games(j, cfg["big_games"], now)
            answered += 1
        except Exception as e:
            note("Partial big games " + l["name"], e)
    if not answered:
        raise ValueError("no scoreboard answered")
    return sorted(out, key=lambda g: g["start"])[:8]


# ---------- key dates that follow live schedules ----------
ESPN_BOARD = "https://site.api.espn.com/apis/site/v2/sports/{}/scoreboard?{}"


def local_day(iso):
    """Leagues set dates in Eastern time. Games without a time yet are stored as midnight Eastern."""
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).date().isoformat()


def mlb_games(j, team_id):
    """Official MLB schedule, oldest first, leaving out postponed and cancelled games."""
    out = []
    for d in j.get("dates", []):
        for g in d["games"]:
            if g["status"]["detailedState"].startswith(("Postponed", "Cancel")):
                continue
            home = g["teams"]["home"]["team"]["id"] == team_id
            out.append({"date": g.get("officialDate") or d["date"], "home": home,
                        "opp": g["teams"]["away" if home else "home"]["team"]["name"]})
    return sorted(out, key=lambda g: g["date"])


def sox_dates(now):
    def first(kind):
        return mlb_games(get_json("https://statsapi.mlb.com/api/v1/schedule?sportId=1&teamId=145"
                                  f"&season={now.year}&gameTypes={kind}"), 145)
    name = lambda what, g: f"{what}, {'vs.' if g['home'] else 'at'} {g['opp']}"
    out, spring, season = {}, first("S"), first("R")
    if spring:
        out["sox_spring"] = {"date": spring[0]["date"], "what": name("First spring training game", spring[0])}
    if season:
        out["sox_opener"] = {"date": season[0]["date"], "what": name("Opening Day", season[0])}
        home = next((g for g in season if g["home"]), None)
        if home:
            out["sox_home"] = {"date": home["date"], "what": name("Home opener", home)}
    return out


def board_days(j, words=None):
    days = []
    for e in j.get("events", []):
        title = next((n["headline"] for n in e["competitions"][0].get("notes", []) if n.get("headline")), "")
        if words is None or any(w in title.lower() for w in words):
            days.append(local_day(e["date"]))
    return {"date": min(days), "end": max(days)} if days else None


def nfl_dates(now):
    year, out = now.year if now.month > 2 else now.year - 1, {}
    for key, week in (("nfl_wildcard", 1), ("super_bowl", 5)):
        d = board_days(get_json(ESPN_BOARD.format("football/nfl", f"dates={year}&seasontype=3&week={week}")))
        if d:
            out[key] = d
    return out


def cfp_dates(now):
    if now.month not in (12, 1):
        return {}
    year = now.year if now.month == 12 else now.year - 1
    span = f"{now:%Y%m%d}-{now + timedelta(days=30):%Y%m%d}"
    found = {}
    for q in (f"dates={year}&seasontype=3&week=1&groups=80&limit=300", f"dates={span}&groups=80&limit=100",
              f"dates={year}&seasontype=3&week=999&groups=80&limit=100"):
        try:
            j = get_json(ESPN_BOARD.format("football/college-football", q))
        except Exception as e:
            note("Partial playoff dates", e)
            continue
        for key, words in (("cfp_semis", ["playoff semifinal"]), ("cfp_final", ["national championship"])):
            days = board_days(j, words)
            if days and key not in found:
                found[key] = days
        if len(found) == 2:
            break
    return found


def iufb_dates(now):
    j = get_json(ESPN.format("football/college-football", 84) + f"?season={now.year}&seasontype=2")
    done, ahead = parse_games(j, 84)
    if done or not ahead:
        return {}
    g = min(ahead, key=lambda g: g["start"])
    return {"iufb_opener": {"date": local_day(g["start"]), "what": f"Season opener {'vs.' if g['home'] else 'at'} {g['opp']}"}}


def merge_dates(listed, live):
    """A live date replaces the listed one. The listed date stays as the backup."""
    out = []
    for d in listed:
        d, new = dict(d), live.get(d.get("auto"))
        d.pop("auto", None)
        if new:
            gap = abs((datetime.fromisoformat(new["date"]) - datetime.fromisoformat(d["date"])).days)
            if gap <= 150:                      # further off than that is a different season
                d["live"] = True
                inside = d.get("end") and d["date"] <= new["date"] <= d["end"]
                if not inside:                  # early placeholders can sit on one day of a weekend
                    if gap:
                        print("Date moved:", d["what"], d["date"], "->", new["date"])
                    d["date"] = new["date"]
                    d.pop("end", None)
                    if new.get("end", new["date"]) != new["date"]:
                        d["end"] = new["end"]
                    d["what"] = new.get("what", d["what"])
        out.append(d)
    return sorted(out, key=lambda d: d["date"])


def live_dates(now):
    live, failed = {}, []
    for label, fn in (("MLB", sox_dates), ("NFL", nfl_dates), ("playoff", cfp_dates), ("IU football", iufb_dates)):
        try:
            live.update(fn(now))
        except Exception as e:
            note("Partial dates " + label, e)
            failed.append(label + " dates")
    return live, failed


# ---------- headlines ----------
def parse_rss(raw, limit, source=""):
    out, seen = [], set()
    for i in ET.fromstring(raw).iter("item"):
        title, url = (i.findtext("title") or "").strip(), (i.findtext("link") or "").strip()
        src = (i.findtext("source") or source).strip()
        if src and title.endswith(" - " + src):
            title = title[:-len(src) - 3]
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        out.append({"title": title, "url": url, "source": src})
        if len(out) == limit:
            break
    if not out:
        raise ValueError("feed had no usable headlines")
    return out


BLOCKED = set()


def parse_bing(raw, limit):
    out = []
    for i in ET.fromstring(raw).iter("item"):
        link = i.findtext("link") or ""
        link = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("url", [link])[0]
        src = next((c.text for c in i if c.tag.endswith("Source") and c.text), "")
        title = (i.findtext("title") or "").strip()
        if title and link.startswith("http"):
            out.append({"title": title, "url": re.sub(r"^http:", "https:", link), "source": src})
    if not out:
        raise ValueError("Bing had no headlines")
    return out[:limit]


def google(q, days=2):
    """Google News search. If Google turns us away, the rest of the run uses Bing News."""
    if "google" not in BLOCKED:
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
            {"q": f"{q} when:{days}d", "hl": "en-US", "gl": "US", "ceid": "US:en"})
        for wait in (0, 6):
            time.sleep(wait)
            try:
                return parse_rss(get(url), 40)
            except urllib.error.HTTPError as e:
                note("Google News", e)
            except ValueError:
                return []                       # it answered, with nothing new
        BLOCKED.add("google")
    return parse_bing(get("https://www.bing.com/news/search?" + urllib.parse.urlencode(
        {"q": q, "format": "rss", "qft": 'interval="7"'})), 40)


def site_feed(f):
    items = parse_rss(get(f["url"]), 30, source=f["source"])
    words = f.get("words")
    return [h for h in items if not words or any(w in h["title"].lower() for w in words)]


def gather(label, sources):
    """Runs each source and takes turns between them. Fails only if every source does."""
    lists = []
    for fn in sources:
        try:
            lists.append(fn())
        except Exception as e:
            note("Partial " + label, e)
    mixed = [h for row in zip_longest(*lists) for h in row if h]
    if not mixed:
        raise ValueError("no source had headlines")
    return mixed


def espn_news(path, team=None):
    return parse_espn_news(get_json(f"https://site.api.espn.com/apis/site/v2/sports/{path}/news?limit=25"
                                    + (f"&team={team}" if team else "")))


def team_news(t, skip):
    mixed = gather(t["name"], [lambda: google(t["query"], 3), *[lambda f=f: site_feed(f) for f in t["feeds"]],
                               lambda: espn_news(t["espn"], t["id"])])
    for each in (1, 3):                         # one story per outlet when there are enough outlets
        out = rank(mixed, 3, t["prefer"], [*skip, *t["exclude"]], per_source=each)
        if len(out) == 3:
            break
    return out


def rank(items, limit, prefer=(), exclude=(), mine=None, max_mine=2, per_source=2):
    """Feed order is the starting point. Preferred outlets and my teams move up;
    excluded words drop out; no outlet or team can take over the list."""
    has = lambda text, w: re.search(r"(?<!\w)" + re.escape(w.lower()) + r"(?!\w)", text)
    scored = []
    for i, h in enumerate(items):
        text = h["title"].lower().replace("’", "'").replace("‘", "'")
        if any(w.lower() in text for w in exclude):
            continue
        h = dict(h)
        tag = next((name for name, words in (mine or {}).items() if any(has(text, w) for w in words)), None)
        if tag:
            h["mine"] = tag
        scored.append((i - (15 if h["source"] in prefer else 0) - (25 if tag else 0), h))
    out, seen, count = [], set(), {}
    for _, h in sorted(scored, key=lambda x: x[0]):
        key = h["title"].lower()
        if key in seen or count.get(h["source"], 0) >= per_source or (h.get("mine") and count.get("mine", 0) >= max_mine):
            continue
        seen.add(key)
        count[h["source"]] = count.get(h["source"], 0) + 1
        count["mine"] = count.get("mine", 0) + bool(h.get("mine"))
        out.append(h)
        if len(out) == limit:
            break
    if not out:
        raise ValueError("no usable headlines")
    return out


def merged_news(feeds, limit, prefer, exclude, per_source):
    """Takes turns between feeds. One broken feed does not empty the card."""
    items = []
    for f in feeds:
        try:
            items.append(parse_rss(get(f["url"]), 25, source=f["source"]))
        except Exception as e:
            note("Partial news " + f["url"], e)
    if not items:
        raise ValueError("no feed answered")
    for row in items:
        for h in row:
            if h["source"] == "The Wall Street Journal":
                h["source"] = "WSJ"
    return rank([h for row in zip_longest(*items) for h in row if h], limit, prefer, exclude, per_source=per_source)


def parse_espn_news(j):
    """Stories only: ESPN's list also holds video clips."""
    out = []
    for a in j.get("articles", []):
        url = a.get("links", {}).get("web", {}).get("href", "")
        leagues = {c.get("description") for c in a.get("categories", []) if c.get("type") == "league"}
        if len(leagues) > 1:                    # general features that ESPN files under every sport
            continue
        if a.get("type") != "Media" and a.get("headline") and url.startswith("https://"):
            out.append({"title": a["headline"].strip(), "url": url, "source": "ESPN"})
    if not out:
        raise ValueError("ESPN list was empty")
    return out


def league_news(l, skip, team_items):
    mixed = gather(l["name"], [
        lambda: espn_news(l["espn"]),
        lambda: google(f"{l['query']} ({' OR '.join('site:' + x for x in l['sites'])})", 2),
        *[lambda f=f: site_feed(f) for f in l["feeds"]], lambda: team_items])
    return pick_league(mixed, l, skip)


def pick_league(mixed, l, skip):
    ranked = rank(mixed, 40, l["prefer"], [*skip, *l["exclude"]], l["mine"], per_source=3)
    # League-wide stories come only from the outlets listed under "prefer".
    trusted = [h for h in ranked if h.get("mine") or h["source"] in l["prefer"]]
    return (trusted if len(trusted) >= 3 else ranked)[:6]


# ---------- posts on X (optional, paid) ----------
def x_get(path, token, **params):
    return get_json("https://api.x.com/2/" + path + "?" + urllib.parse.urlencode(params),
                    headers={"Authorization": "Bearer " + token})


def x_posts(cfg, ids, token):
    """Independent voices only. Reads at most x_posts_per_group posts for each group."""
    people = {a["handle"].lower(): a for v in cfg["voices"] for a in v["accounts"]}
    missing = [h for h in people if h not in ids]
    if missing:                                     # looked up once, then remembered
        for u in x_get("users/by", token, usernames=",".join(missing)).get("data", []):
            ids[u["username"].lower()] = u["id"]
    by_id = {v: k for k, v in ids.items()}
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {}
    for v in cfg["voices"]:
        q = "(" + " OR ".join("from:" + a["handle"] for a in v["accounts"]) + ") -is:retweet -is:reply"
        r = x_get("tweets/search/recent", token, query=q, start_time=since, sort_order="relevancy",
                  max_results=max(10, cfg["x_posts_per_group"]), **{"tweet.fields": "author_id,public_metrics"})
        out[v["group"]] = pick_posts(r.get("data", []), by_id, people)
    return out


def pick_posts(posts, by_id, people, limit=3):
    def score(p):
        m = p.get("public_metrics", {})
        return m.get("reply_count", 0) * 3 + m.get("quote_count", 0) * 3 + m.get("like_count", 0) * .2   # favors discussion
    out, used = [], {}
    for p in sorted(posts, key=score, reverse=True):
        h = by_id.get(p["author_id"])
        text = html.unescape(re.sub(r"https://t\.co/\S+", "", p["text"])).strip()
        if h not in people or len(text) < 50 or "portal" in text.lower() or used.get(h, 0) == 2:
            continue
        used[h] = used.get(h, 0) + 1
        out.append({"name": people[h]["name"], "handle": people[h]["handle"], "text": text,
                    "url": f"https://x.com/{people[h]['handle']}/status/{p['id']}"})
        if len(out) == limit:
            break
    return out


# ---------- markets ----------
def parse_index(name, j):
    r = j["chart"]["result"][0]
    rows = [(t, c) for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c]
    (_, prev), (ts, close) = rows[-2:]
    return {"name": name, "close": round(close, 2), "pct": round((close / prev - 1) * 100, 2)}, ts


def indexes(c):
    out = []
    for name, sym in c.items():
        x, ts = parse_index(name, get_json(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=10d&interval=1d"))
        out.append(x)
    return out, "Close on " + datetime.fromtimestamp(ts, TZ).strftime("%A, %B %-d") + "."


# ---------- daily read ----------
def lesson(cfg, today):
    topic = cfg["topics"][today.toordinal() % len(cfg["topics"])]
    q = urllib.parse.urlencode({"action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1,
                                "format": "json", "titles": topic})
    page = next(iter(get_json("https://en.wikipedia.org/w/api.php?" + q)["query"]["pages"].values()))
    text, title = page["extract"], page["title"]
    src = [{"title": f"Wikipedia: {title}",
            "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))}]
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        intro = [p for p in text.split("\n== ")[0].split("\n") if p.strip()]
        return {"title": title, "ai": False, "body": intro, "sources": src}
    prompt = ("Write an engaging 1,300 to 1,700 word explainer for a curious adult who knows nothing about this topic. "
              "Use only facts in the article below, in your own words. Explain why it matters, and say where accounts "
              "are disputed. Plain text only: first line is a headline of at most nine words, then paragraphs separated "
              "by blank lines, with three to five section headings each on its own line starting with '## '.\n\n"
              f"<article title=\"{title}\">\n{text[:60000]}\n</article>")
    r = get_json("https://api.anthropic.com/v1/messages",
                 data=json.dumps({"model": cfg["model"], "max_tokens": 8000,
                                  "messages": [{"role": "user", "content": prompt}]}).encode(),
                 headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    if r.get("stop_reason") == "max_tokens":
        raise ValueError("lesson was cut off")
    return parse_lesson("".join(b.get("text", "") for b in r["content"] if b["type"] == "text"), src)


def parse_lesson(out, src):
    head, _, body = out.strip().partition("\n")
    parts = []
    for block in re.split(r"\n\s*\n", body.strip()):
        block = block.strip()
        if block.startswith("## ") and "\n" in block:          # heading glued to its paragraph
            h, _, rest = block.partition("\n")
            parts += [h.strip(), rest.strip()]
        elif block:
            parts.append(block)
    if len(" ".join(parts).split()) < 500:
        raise ValueError("lesson too short")
    return {"title": head.lstrip("# ").strip(), "ai": True, "body": parts, "sources": src}


# ---------- put it together ----------
def build(cfg, old, now):
    PROBLEMS.clear()
    BLOCKED.clear()
    new, stale = dict(old), []

    def attempt(label, fn):
        try:
            return fn()
        except Exception as e:
            note("FAILED " + label, e)
            stale.append(label)

    new["weather"] = attempt("weather", lambda: weather(cfg["weather"])) or old["weather"]
    before = {t["name"]: t for t in old["teams"]}
    new["teams"] = []
    for t in cfg["teams"]:
        row = {"record": "", "last": None, "next": None, "news": [], **before.get(t["name"], {}), "name": t["name"]}
        g = attempt(t["name"] + " scores", lambda: games(t))
        if g:
            row.update(g)
            if g["next"]: row.pop("idle", None)
        row["news"] = attempt(t["name"] + " headlines", lambda: team_news(t, cfg["skip"])) or row["news"]
        new["teams"].append(row)
    new["national"] = attempt("national news", lambda: merged_news(cfg["news"]["national"], 6, (), [*cfg["skip"], *cfg["skip_news"]], 3)) or old["national"]
    new["watch"] = attempt("big games", lambda: big_games(cfg, now)) or []     # never show an old schedule
    was = {l["name"]: l for l in old["leagues"]}
    new["leagues"] = []
    for l in cfg["leagues"]:
        own = [h for t in new["teams"] for c in cfg["teams"] if c["name"] == t["name"] and c["espn"] == l["espn"] for h in t["news"]]
        news = attempt(l["name"] + " news", lambda: league_news(l, cfg["skip"], own))
        new["leagues"].append({"name": l["name"], "news": news or was.get(l["name"], {}).get("news", [])})
    token = os.environ.get("X_BEARER_TOKEN")
    if token:
        ids = dict(old.get("x_ids", {}))
        new["posts"] = attempt("posts on X", lambda: x_posts(cfg, ids, token)) or {}   # never show old posts as new
        new["x_ids"] = ids
    else:
        new["posts"] = {}
    m = dict(old["markets"])
    m["news"] = attempt("market news", lambda: merged_news(cfg["news"]["markets"], 6, cfg["news"]["markets_prefer"], [*cfg["skip"], *cfg["skip_news"]], 3)) or m["news"]
    idx = attempt("market indexes", lambda: indexes(cfg["indexes"]))
    if idx: m["indexes"], m["note"] = idx
    new["markets"] = m
    new["lesson"] = attempt("daily read", lambda: lesson(cfg, now.date())) or old["lesson"]
    live, failed = live_dates(now)
    stale += failed
    new["dates"] = merge_dates(cfg["dates"], live)
    for k in ("alerts", "tba", "voices"):
        new[k] = cfg[k]
    new["problems"] = list(PROBLEMS)
    new["updated"], new["stale"] = now.isoformat(timespec="seconds"), stale
    return new


if __name__ == "__main__":
    cfg, old = json.load(open("config.json")), json.load(open("data.json"))
    data = build(cfg, old, datetime.now(TZ))
    json.dump(data, open("data.json", "w"), indent=1, ensure_ascii=False)
    print("Done. Not refreshed:", ", ".join(data["stale"]) or "nothing")
