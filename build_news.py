"""Builds news.json for The Tucker Times.

Runs every morning on GitHub (see .github/workflows/daily-news.yml).
Uses only Python's standard library and Google News RSS feeds, so there
is nothing to install and no API key to manage.
"""
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BASE = "https://news.google.com/rss"
TAIL = "hl=en-US&gl=US&ceid=US:en"


# Stories Tucker doesn't need in the Denver section
DENVER_SKIP = re.compile(r"council|mayor|johnston|election|candidate|legislat|lawmaker|governor|polis|ballot|campaign|democrat|republican|donor|"
                         r"ordinance|zoning|budget|audit|ceo|board|nonprofit|lawsuit|court|judge|"
                         r"broncos|nuggets|avalanche|\bavs\b|rockies|rapids|buffs|\bcu\b|jokic|payton|bo nix|nfl|nba|nhl|mlb|mls|"
                         r"shooting|shot|killed|murder|homicide|arrest|police|crash|dies|died|death|stabb|charged|sentenced|suspect|fire kills", re.I)


def search(q):
    return f"{BASE}/search?q={urllib.parse.quote(q)}&{TAIL}"


def topic(name):
    return f"{BASE}/headlines/section/topic/{name}?{TAIL}"


# Each section: (feed URL or list of feed URLs, how many stories to keep).
# With a list, earlier feeds fill first: Boston teams pull from the Globe
# (Tucker subscribes) and top up from everywhere else.
SECTIONS = {
    # Hometowns: free local TV, radio and community sites first (the local newspapers have paywalls)
    "nsb":      ([search('"New Smyrna Beach" when:7d'), search('site:wesh.com Volusia when:4d'), search('site:clickorlando.com Volusia when:4d'),
                  search('"Volusia County" OR Edgewater OR "Port Orange" when:4d')], 5),
    "oob":      ([search('"Old Orchard Beach" OR Saco OR Biddeford OR Scarborough when:7d'), search('site:wmtw.com when:3d'),
                  search('site:newscentermaine.com when:3d')], 5),
    "florida":  ([search('site:wesh.com when:2d'), search('site:clickorlando.com when:2d'), search('site:mynews13.com when:2d'),
                  search('"Central Florida" OR Orlando OR Daytona OR "Space Coast" when:2d')], 5),
    "maine":    ([search('site:wmtw.com when:2d'), search('site:newscentermaine.com when:2d'), search('site:mainepublic.org when:3d'),
                  search('site:wcvb.com when:2d'), search('site:nbcboston.com when:2d')], 5),
    # Boston teams: NBC Sports Boston first, then other free sources
    "bruins":   ([search('site:nbcsportsboston.com Bruins when:3d'), search('"Boston Bruins" when:2d')], 5),
    "nhl":      ([search('site:nhl.com when:1d -Bruins'), search('NHL when:1d -Bruins')], 4),
    "celtics":  ([search('site:nbcsportsboston.com Celtics when:3d'), search('"Boston Celtics" when:2d')], 3),
    "patriots": ([search('site:nbcsportsboston.com Patriots when:3d'), search('"New England Patriots" when:2d')], 3),
    "redsox":   ([search('site:nbcsportsboston.com "Red Sox" when:5d'), search('"Boston Red Sox" when:3d')], 3),
    "golf":     ([search('site:pgatour.com when:3d'), search('"PGA Tour" OR golf when:2d')], 3),
    # Jenna's Denver Update: free Denver outlets; politics, sports, crime and niche news filtered out below
    "denver":   ([search('Denver (restaurant OR opens OR snow OR weather OR zoo OR museum OR festival OR "things to do" OR mountains OR ski OR holiday) when:3d'),
                  search('site:9news.com Denver when:2d'), search('site:denverite.com when:3d'), search('site:denver7.com when:2d')], 3),
    # Nation and world: straight-news wire services and public broadcasters only (see NEUTRAL below)
    "nation":   ([search('site:apnews.com politics when:1d'), search('site:apnews.com "U.S." when:1d'), search('site:npr.org politics when:1d'),
                  search('site:pbs.org newshour when:2d'), f"{BASE}?{TAIL}"], 20),
    "world":    ([search('site:apnews.com world when:1d'), search('site:bbc.com world when:1d'), search('site:npr.org world when:1d')], 12),
}

# Sites with paywalls: never linked, since Tucker can't read them
PAYWALLED = {
    "bostonglobe.com", "bostonherald.com", "nytimes.com", "wsj.com", "washingtonpost.com", "bloomberg.com", "theathletic.com",
    "ft.com", "economist.com", "theatlantic.com", "newyorker.com", "latimes.com", "businessinsider.com", "barrons.com",
    "pressherald.com", "centralmaine.com", "sunjournal.com", "bangordailynews.com", "news-journalonline.com",
    "orlandosentinel.com", "floridatoday.com", "tampabay.com", "sun-sentinel.com", "denverpost.com", "denvergazette.com",
    "seattletimes.com", "chicagotribune.com", "theinformation.com",
}
# For national and world news: straight-news wires and public broadcasters, no opinion outlets on either side
NEUTRAL = {"apnews.com", "npr.org", "pbs.org", "bbc.com", "bbc.co.uk", "abcnews.go.com", "cbsnews.com", "nbcnews.com", "upi.com", "csmonitor.com"}
OPINION = re.compile(r"\b(opinion|op-ed|editorial|column|analysis:|commentary)\b", re.I)


def domain(url):
    host = urllib.parse.urlparse(url or "").netloc.lower()
    return host[4:] if host.startswith("www.") else host


def allowed(story, neutral_only=False):
    d = story.get("domain", "")
    if any(d == p or d.endswith("." + p) for p in PAYWALLED):
        return False
    if OPINION.search(story["title"]):
        return False
    if neutral_only and not any(d == n or d.endswith("." + n) for n in NEUTRAL):
        return False
    return True
LEAD_FEED = f"{BASE}?{TAIL}"  # Google News top stories

# Boston teams for "This Week in Boston Sports" (ESPN's public schedule feed)
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
TEAMS = [
    ("Bruins", "hockey/nhl", "bos"),
    ("Celtics", "basketball/nba", "bos"),
    ("Patriots", "football/nfl", "ne"),
    ("Red Sox", "baseball/mlb", "bos"),
]


# Video of the day: one channel per day, in rotation (YouTube's public feeds, no key needed)
VIDEO_CHANNELS = [
    ("Animal compilation", "UCPIvT-zcQl2H0vabdXJGcpg", "The Pet Collective"),
    ("Fail compilation", "UCPDis9pjXuqyI7RYLJ-TTSA", "FailArmy"),
    ("Stand-up comedy", "UCvlVuntLjdURVD3b3Hx7kxw", "Dry Bar Comedy"),
]
YT = "{http://www.youtube.com/xml/schemas/2015}"
ATOM = "{http://www.w3.org/2005/Atom}"


def channel_videos(channel_id):
    req = urllib.request.Request(f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}",
                                 headers={"User-Agent": "Mozilla/5.0 (TuckerTimes)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET.fromstring(r.read())
    vids = []
    for e in root.iter(ATOM + "entry"):
        vid = e.findtext(YT + "videoId")
        title = (e.findtext(ATOM + "title") or "").strip()
        link = (e.find(ATOM + "link").get("href") if e.find(ATOM + "link") is not None else "")
        if vid and title and "/shorts/" not in link:
            vids.append({"id": vid, "title": title})
    return vids


def pick_video(today):
    """Same video all day; a new one each morning."""
    try:
        with open("news.json", encoding="utf-8") as f:
            old = json.load(f).get("video")
        if old and old.get("date") == today:
            return old
    except Exception:
        pass
    n = datetime.fromisoformat(today).toordinal()
    for k in range(len(VIDEO_CHANNELS)):
        category, cid, name = VIDEO_CHANNELS[(n + k) % len(VIDEO_CHANNELS)]
        try:
            vids = channel_videos(cid)
        except Exception as e:
            print(f"{name} feed failed:", e)
            continue
        # Prefer real compilations / full sets over short clips and promos
        good = [v for v in vids if any(w in v["title"].lower() for w in ("compilation", "funniest", "best", "fails", "week", "stand-up", "standup", "comedy", "|"))] or vids
        if good:
            v = good[(n // len(VIDEO_CHANNELS)) % len(good)]
            return {**v, "channel": name, "category": category, "date": today}
    return None


# Tides near his Freedom Boat Club docks (NOAA predictions, high and low only)
TIDE_STATIONS = {
    "fl": "8721164",  # New Smyrna Beach, North Causeway (by the Freedom Boat Club dock)
    "me": "8418150",  # Portland, Casco Bay (Portland and South Portland clubs)
}


def tides(station, today):
    url = ("https://api.tidesandcurrents.noaa.gov/api/prod/datagetter?product=predictions"
           f"&application=TuckerTimes&begin_date={today.replace('-', '')}&range=48&datum=MLLW"
           f"&station={station}&time_zone=lst_ldt&units=english&interval=hilo&format=json")
    return [{"t": p["t"], "v": p["v"], "type": p["type"]} for p in get_json(url).get("predictions", [])]


def atlantic_standings():
    data = get_json("https://api-web.nhle.com/v1/standings/now")
    rows = [s for s in data.get("standings", []) if s.get("divisionName") == "Atlantic"]
    rows.sort(key=lambda s: s.get("divisionSequence", 99))
    return [{
        "team": (s.get("teamCommonName") or {}).get("default") or (s.get("teamName") or {}).get("default"),
        "abbr": (s.get("teamAbbrev") or {}).get("default"),
        "gp": s.get("gamesPlayed"), "w": s.get("wins"), "l": s.get("losses"),
        "otl": s.get("otLosses"), "pts": s.get("points"),
    } for s in rows]


def latest_rosenfelt(year):
    """Newest David Rosenfelt book from Open Library, if it's from this year or next."""
    data = get_json("https://openlibrary.org/search.json?author=David+Rosenfelt&sort=new&limit=15"
                    "&fields=title,first_publish_year,author_name")
    skip = ("box set", "collection", "bundle", "books 1", "omnibus", "set:", "summary", "study guide", "workbook", "analysis")
    for d in data.get("docs", []):
        t, y = d.get("title", ""), d.get("first_publish_year")
        if not t or not y or any(s in t.lower() for s in skip):
            continue
        if "David Rosenfelt" not in (d.get("author_name") or []):
            continue
        return {"title": t, "year": y} if y >= year else None
    return None


def dad_joke(today):
    """One clean dad joke per day from icanhazdadjoke.com."""
    try:
        with open("news.json", encoding="utf-8") as f:
            old = json.load(f).get("joke")
        if old and old.get("date") == today:
            return old
    except Exception:
        pass
    req = urllib.request.Request("https://icanhazdadjoke.com/", headers={
        "Accept": "application/json",
        "User-Agent": "The Tucker Times (https://github.com/thecolefamily/tucker-times)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        j = json.loads(r.read())
    return {"text": j["joke"].strip(), "date": today}


def book_list():
    """Read the Book of the Week list straight out of index.html, so there's only one list to maintain."""
    import re
    page = open("index.html", encoding="utf-8").read()
    block = page[page.index("const BOOKS=["):page.index("];", page.index("const BOOKS=["))]
    return re.findall(r"\['([^']+)','([^']+)','[^']+','", block)


def book_covers():
    """Cover images from Open Library, looked up once per book and remembered in news.json."""
    try:
        with open("news.json", encoding="utf-8") as f:
            covers = json.load(f).get("covers") or {}
    except Exception:
        covers = {}
    looked = 0
    for title, author in book_list():
        if title in covers or looked >= 60:
            continue
        looked += 1
        q = urllib.parse.urlencode({"title": title.replace("’", "'"), "author": author.split(" & ")[0].replace("’", "'"),
                                    "limit": 5, "fields": "cover_i,title"})
        try:
            docs = get_json(f"https://openlibrary.org/search.json?{q}").get("docs", [])
            cid = next((d["cover_i"] for d in docs if d.get("cover_i")), None)
            covers[title] = f"https://covers.openlibrary.org/b/id/{cid}-L.jpg?default=false" if cid else ""
        except Exception as e:
            print(f"cover for {title} failed:", e)
    # Keep a copy of each cover next to the paper, so it loads instantly (Open Library's image server is slow)
    os.makedirs("covers", exist_ok=True)
    local = {}
    for title, url in covers.items():
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        path = f"covers/{slug}.jpg"
        if not os.path.exists(path) and url.startswith("https://covers.openlibrary.org/"):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (TuckerTimes)"})
                with urllib.request.urlopen(req, timeout=40) as r:
                    data = r.read()
                if len(data) > 2000:
                    with open(path, "wb") as f:
                        f.write(data)
            except Exception as e:
                print(f"cover download for {title} failed:", e)
        if os.path.exists(path):
            local[title] = path
    return covers, local


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (TuckerTimes)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def score(c):
    s = c.get("score")
    if isinstance(s, dict):
        return s.get("displayValue")
    return s


def team_week(name, path, abbr, now):
    data = get_json(f"{ESPN}/{path}/teams/{abbr}/schedule")
    games = []
    for ev in data.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        sides = comp.get("competitors") or []
        us = next((c for c in sides if (c.get("team") or {}).get("abbreviation", "").lower() == abbr), None)
        them = next((c for c in sides if c is not us), None)
        if not us or not them:
            continue
        when = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
        status = (comp.get("status") or ev.get("status") or {}).get("type", {})
        venue = comp.get("venue") or {}
        addr = venue.get("address") or {}
        tv = next((b.get("media", {}).get("shortName") for b in comp.get("broadcasts") or []
                   if (b.get("type") or {}).get("shortName") == "TV"), None)
        games.append({
            "date": when.isoformat(),
            "home": us.get("homeAway") == "home",
            "opp": (them.get("team") or {}).get("shortDisplayName") or (them.get("team") or {}).get("displayName"),
            "venue": venue.get("fullName"),
            "city": ", ".join(x for x in [addr.get("city"), addr.get("state")] if x),
            "tv": tv,
            "done": bool(status.get("completed")),
            "detail": status.get("shortDetail"),
            "us": score(us), "them": score(them),
            "won": us.get("winner"),
        })
    games.sort(key=lambda g: g["date"])
    done = [g for g in games if g["done"]]
    last = done[-1] if done else None
    # Only show a "last game" from the past three weeks; otherwise it's the offseason
    if last and (now - datetime.fromisoformat(last["date"])).days > 21:
        last = None
    week = [g for g in games if not g["done"]
            and 0 <= (datetime.fromisoformat(g["date"]) - now).total_seconds() <= 7 * 86400 + 6 * 3600]
    return {"team": name, "last": last, "next": week}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (TuckerTimes)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET.fromstring(r.read())
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        source = (it.findtext("source") or "").strip()
        src_el = it.find("source")
        src_url = src_el.get("url", "") if src_el is not None else ""
        # Google adds " - Source Name" to the end of each headline
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)]
        link = (it.findtext("link") or "").strip()
        if title and link.startswith("https://"):
            items.append({"title": title, "source": source or "News", "url": link, "domain": domain(src_url)})
    return items


def main():
    seen = set()

    def fresh(items, n):
        out = []
        for s in items:
            key = s["title"].lower()[:60]
            if key in seen:
                continue
            seen.add(key)
            out.append(s)
            if len(out) == n:
                break
        return out

    try:
        # Lead story: the top Google News story from a neutral source, falling back to AP's latest
        tops = [s for s in fetch(LEAD_FEED) + fetch(search('site:apnews.com when:1d')) if allowed(s, neutral_only=True)]
        lead = fresh(tops, 1)[0]
    except Exception as e:
        print("lead failed:", e)
        lead = None

    sections = {}
    for name, (urls, n) in SECTIONS.items():
        pool = []
        for url in (urls if isinstance(urls, list) else [urls]):
            try:
                pool += fetch(url)
            except Exception as e:
                print(f"{name} feed failed:", e)
        pool = [s for s in pool if allowed(s, neutral_only=name in ("nation", "world"))]
        if name == "denver":
            pool = [s for s in pool if not DENVER_SKIP.search(s["title"])]
        sections[name] = fresh(pool, n)

    # If almost everything failed, keep yesterday's paper instead of printing a blank one
    if sum(len(v) for v in sections.values()) < 10:
        raise SystemExit("Too few stories fetched; keeping the existing news.json")

    if lead is None:
        lead = sections["nation"][0] if sections["nation"] else {"title": "Good morning, Tucker", "source": "The Tucker Times", "url": ""}
    lead["kicker"] = "Top Story"

    games = []
    now = datetime.now(timezone.utc)
    for name, path, abbr in TEAMS:
        try:
            games.append(team_week(name, path, abbr, now))
        except Exception as e:
            print(f"{name} schedule failed:", e)
            games.append({"team": name, "last": None, "next": []})

    today_et = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    video = pick_video(today_et)

    def safe(name, fn, *args):
        try:
            return fn(*args)
        except Exception as e:
            print(f"{name} failed:", e)
            return None

    tide_data = {k: safe(f"tides {k}", tides, sid, today_et) or [] for k, sid in TIDE_STATIONS.items()}
    standings = safe("standings", atlantic_standings) or []
    rosenfelt = safe("rosenfelt", latest_rosenfelt, int(today_et[:4]))
    joke = safe("joke", dad_joke, today_et)
    covers, local_covers = safe("covers", book_covers) or ({}, {})

    data = {
        "updated": datetime.now(timezone.utc).isoformat(),
        "video": video,
        "tides": tide_data,
        "standings": standings,
        "rosenfelt": rosenfelt,
        "joke": joke,
        "covers": covers,
        "cover_files": local_covers,
        "games": games,
        "lead": lead,
        "sections": sections,
    }
    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("Wrote news.json:", {k: len(v) for k, v in sections.items()})


if __name__ == "__main__":
    main()
