#!/usr/bin/env python3
"""Nerd em Cena - agregador de notícias.

Lê feeds RSS/Atom de fontes públicas, classifica cada matéria (categoria, rumor,
trailer, anúncio, urgente) e grava noticias.json. Só usa a biblioteca padrão.
Guarda apenas título, resumo curto, imagem e link: o texto completo fica na fonte.

Uso:  python3 aggregator.py
Opcional: TMDB_API_KEY=<chave v3> para listar próximas estreias (themoviedb.org).
"""
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import unicodedata
import urllib.request
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

DATA = Path(os.environ.get("NERD_DATA_DIR") or Path(__file__).parent)
OUT = DATA / "noticias.json"
DB = DATA / "noticias.db"
KEEP_DB_DAYS = 60
MAX_AGE_DAYS = 14
MAX_PER_SOURCE = 30
MAX_ITEMS = 300
TIMEOUT = 20
UA = "Mozilla/5.0 (compatible; NerdEmCenaBot/1.0; agregador de manchetes com link para a fonte)"

# hint = categoria padrão da fonte quando nenhuma palavra-chave resolve.
# Edite à vontade: feeds que não responderem são só registrados e ignorados.
SOURCES = [
    # Em português
    dict(name="Jovem Nerd", site="https://jovemnerd.com.br", urls=["https://jovemnerd.com.br/feed/"], hint=None),
    dict(name="Omelete", site="https://www.omelete.com.br", urls=["https://www.omelete.com.br/rss", "https://www.omelete.com.br/feed"], hint=None),
    dict(name="AdoroCinema", site="https://www.adorocinema.com", urls=["https://www.adorocinema.com/rss/noticias.xml", "https://www.adorocinema.com/rss/"], hint="filmes"),
    dict(name="CinePOP", site="https://www.cinepop.com.br", urls=["https://www.cinepop.com.br/feed"], hint="filmes"),
    dict(name="Legião dos Heróis", site="https://www.legiaodosherois.com.br", urls=["https://www.legiaodosherois.com.br/feed"], hint=None),
    dict(name="IGN Brasil", site="https://br.ign.com", urls=["https://br.ign.com/feed.xml"], hint="games"),
    dict(name="TecMundo", site="https://www.tecmundo.com.br", urls=["https://rss.tecmundo.com.br/feed"], hint=None),
    # Em inglês (cinema, séries, quadrinhos)
    dict(name="Variety", site="https://variety.com", urls=["https://variety.com/feed/"], hint=None),
    dict(name="Deadline", site="https://deadline.com", urls=["https://deadline.com/feed/"], hint=None),
    dict(name="The Hollywood Reporter", site="https://www.hollywoodreporter.com", urls=["https://www.hollywoodreporter.com/feed/"], hint=None),
    dict(name="Collider", site="https://collider.com", urls=["https://collider.com/feed/"], hint="filmes"),
    dict(name="Screen Rant", site="https://screenrant.com", urls=["https://screenrant.com/feed/"], hint=None),
    dict(name="CBR", site="https://www.cbr.com", urls=["https://www.cbr.com/feed/"], hint=None),
    dict(name="ComicBook.com", site="https://comicbook.com", urls=["https://comicbook.com/feed/"], hint=None),
    # Animes
    dict(name="Anime News Network", site="https://www.animenewsnetwork.com", urls=["https://www.animenewsnetwork.com/all/rss.xml?ann-edition=us"], hint="animes"),
    dict(name="Crunchyroll News", site="https://www.crunchyroll.com/news", urls=["https://cr-news-api-service.prd.crunchyroll.com/v1/en-US/rss"], hint="animes"),
    # Games
    dict(name="IGN", site="https://www.ign.com", urls=["https://feeds.ign.com/ign/all", "https://www.ign.com/rss/v2/articles/feed"], hint=None),
    dict(name="GameSpot", site="https://www.gamespot.com", urls=["https://www.gamespot.com/feeds/news/"], hint="games"),
    dict(name="Polygon", site="https://www.polygon.com", urls=["https://www.polygon.com/rss/index.xml"], hint=None),
    dict(name="Kotaku", site="https://kotaku.com", urls=["https://kotaku.com/rss"], hint="games"),
]

CATEGORY_WORDS = {
    "marvel": ["marvel", "mcu", "vingadores", "avengers", "homem-aranha", "spider-man", "x-men", "deadpool",
               "wolverine", "capitao america", "captain america", "thor", "homem de ferro", "iron man",
               "guardioes da galaxia", "guardians of the galaxy", "pantera negra", "black panther",
               "quarteto fantastico", "fantastic four", "doutor estranho", "doctor strange", "loki",
               "feiticeira escarlate", "scarlet witch", "shang-chi", "ms. marvel", "kevin feige"],
    "dc": ["dc studios", "dceu", "dcu", "batman", "superman", "mulher-maravilha", "wonder woman",
           "aquaman", "liga da justica", "justice league", "lanterna verde", "green lantern", "coringa",
           "joker", "gotham", "peacemaker", "supergirl", "robin", "arlequina", "harley quinn",
           "james gunn", "the flash", "dc comics", "dc universe"],
    "animes": ["anime", "animes", "manga", "mangas", "crunchyroll", "shonen", "one piece", "naruto",
               "dragon ball", "jujutsu kaisen", "demon slayer", "kimetsu", "my hero academia",
               "attack on titan", "shingeki", "studio ghibli", "ghibli", "chainsaw man", "bleach",
               "funimation", "isekai", "otaku", "light novel", "mappa", "ufotable"],
    "games": ["game", "games", "jogo", "jogos", "playstation", "ps5", "ps4", "xbox", "nintendo", "switch 2",
              "steam", "gta", "zelda", "pokemon", "rpg", "esports", "gamer", "dlc", "console", "videogame",
              "video game", "fortnite", "minecraft", "elden ring", "resident evil", "call of duty"],
    "series": ["serie", "series", "temporada", "season", "episodio", "episode", "netflix", "hbo",
               "disney+", "prime video", "apple tv", "paramount+", "streaming", "showrunner", "sitcom",
               "stranger things", "the boys", "the last of us", "house of the dragon", "mini-serie",
               "miniserie", "tv show"],
    "filmes": ["filme", "filmes", "film", "movie", "movies", "cinema", "bilheteria", "box office",
               "estreia", "diretor", "director", "oscar", "blockbuster", "sequencia", "sequel",
               "reboot", "spin-off", "animacao", "pixar", "star wars", "avatar", "dune", "duna"],
}
# Marvel/DC vencem quando a matéria os cita; depois a ordem abaixo.
CATEGORY_ORDER = ["marvel", "dc", "animes", "games", "series", "filmes"]

RUMOR_WORDS = ["rumor", "rumors", "rumores", "rumour", "rumours", "rumored", "rumoured", "vazamento", "vazamentos",
               "vazou", "vazado", "vazada", "leak", "leaks", "leaked", "supostamente", "alegadamente",
               "reportedly", "segundo fontes", "boato", "boatos", "insider", "speculation", "especulacao",
               "especulacoes", "allegedly"]
TRAILER_WORDS = ["trailer", "trailers", "teaser", "teasers", "primeiro olhar", "first look", "clipe",
                 "clip", "sneak peek", "novo video"]
ANNOUNCE_WORDS = ["anuncia", "anunciado", "anunciou", "anuncio", "announces", "announced", "announce",
                  "confirma", "confirmado", "confirmada", "confirms", "confirmed", "revela", "revelado",
                  "reveals", "revealed", "data de estreia", "release date", "renovada", "renovado",
                  "renewed", "cancelada", "cancelado", "cancelled", "canceled"]
URGENT_WORDS = ["urgente", "breaking", "acaba de", "just announced", "just in", "morre", "morreu",
                "dies", "died", "passes away", "falece", "faleceu", "cancelada", "cancelado",
                "cancelled", "canceled"]
STOPWORDS = set("com para sobre pela pelo uma uns umas dos das nos nas que por mais como esta este esse essa "
                "from with that this have will after about into over their they what when your the and "
                "for are not but has was its new".split())


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def compile_words(words):
    parts = [re.escape(norm(w)).replace(r"\ ", r"\s+") for w in words]
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(parts) + r")(?![a-z0-9])")


CAT_RE = {k: compile_words(v) for k, v in CATEGORY_WORDS.items()}
RUMOR_RE = compile_words(RUMOR_WORDS)
TRAILER_RE = compile_words(TRAILER_WORDS)
ANNOUNCE_RE = compile_words(ANNOUNCE_WORDS)
URGENT_RE = compile_words(URGENT_WORDS)


def classify(title, summary, feed_cats, hint):
    text = norm(f"{title} {summary} {' '.join(feed_cats)}")
    head = norm(title)
    category = None
    for key in CATEGORY_ORDER:
        if CAT_RE[key].search(head):
            category = key
            break
    if category is None:
        for key in CATEGORY_ORDER:
            if CAT_RE[key].search(text):
                category = key
                break
    category = category or hint or "geral"
    # O tipo olha título e resumo; "insider"/"leak" no texto corrido também contam.
    if RUMOR_RE.search(head) or RUMOR_RE.search(norm(summary)) or RUMOR_RE.search(norm(" ".join(feed_cats))):
        kind = "rumor"
    elif TRAILER_RE.search(head):
        kind = "trailer"
    elif ANNOUNCE_RE.search(head):
        kind = "anuncio"
    else:
        kind = "noticia"
    return category, kind, bool(URGENT_RE.search(head))


def ln(tag):
    return tag.rsplit("}", 1)[-1]


def clean_text(s):
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"(The post .{0,300} appeared first on .*|O post .{0,300} apareceu primeiro em .*)$", "", s).strip()
    s = re.sub(r"\s*(\[…\]|\[\.\.\.\]|Read more|Leia mais).*$", "", s).strip()
    return s


def shorten(s, n=220):
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0].rstrip(" ,;:.-")
    return cut + "…"


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def https_url(u):
    u = (u or "").strip()
    if u.startswith("//"):
        u = "https:" + u
    if u.startswith("http://"):
        u = "https://" + u[7:]
    return u if u.startswith("https://") else None


MRSS = "{http://search.yahoo.com/mrss/}"


def parse_feed(data):
    root = ET.fromstring(data)
    out = []
    for node in root.iter():
        if ln(node.tag) not in ("item", "entry"):
            continue
        e = {"title": "", "link": "", "summary": "", "content": "", "dates": {}, "image": None, "cats": []}
        for c in node:
            name = ln(c.tag)
            ns_media = c.tag.startswith(MRSS)
            text = (c.text or "").strip()
            if name == "title" and not ns_media:
                e["title"] = text
            elif name == "link":
                href = c.get("href")
                if href:
                    if c.get("rel") in (None, "alternate"):
                        e["link"] = href
                elif text:
                    e["link"] = text
            elif name in ("description", "summary"):
                e["summary"] = text
            elif name in ("encoded", "content") and not ns_media:
                e["content"] = text
            elif name in ("pubDate", "published", "updated", "date"):
                e["dates"].setdefault(name, text)
            elif name == "category":
                v = c.get("term") or text
                if v:
                    e["cats"].append(v)
            elif ns_media and name in ("thumbnail", "content") and c.get("url") and not e["image"]:
                if name == "thumbnail" or (c.get("medium") == "image" or (c.get("type") or "").startswith("image")):
                    e["image"] = c.get("url")
            elif name == "enclosure" and (c.get("type") or "").startswith("image") and not e["image"]:
                e["image"] = c.get("url")
            elif ns_media and name == "group":
                for g in c:
                    if ln(g.tag) in ("thumbnail", "content") and g.get("url") and not e["image"]:
                        e["image"] = g.get("url")
        if not e["image"]:
            m = re.search(r'<img[^>]+src=["\']([^"\']+)', (e["content"] or "") + (e["summary"] or ""), re.I)
            if m:
                e["image"] = html.unescape(m.group(1))
        d = e["dates"]
        e["published"] = parse_date(d.get("published") or d.get("pubDate") or d.get("date") or d.get("updated"))
        out.append(e)
    return out


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read(6_000_000)


def canon_link(u):
    u = re.sub(r"#.*$", "", u.strip())
    u = re.sub(r"([?&])(utm_[^=&]+|fbclid|gclid)=[^&]*", r"\1", u)
    return re.sub(r"[?&]+$", "", u)


def tokens(title):
    return {w for w in re.findall(r"[a-z0-9]{4,}", norm(title)) if w not in STOPWORDS}


def mark_clusters(items, now):
    """Conta quantas fontes diferentes cobriram a mesma história nas últimas 6 h."""
    recent = [i for i in items if now - datetime.fromisoformat(i["published"]) < timedelta(hours=6)]
    toks = {i["id"]: tokens(i["title"]) for i in recent}
    for i in recent:
        srcs = {i["source"]}
        a = toks[i["id"]]
        for j in recent:
            if j["source"] in srcs:
                continue
            b = toks[j["id"]]
            inter = len(a & b)
            if inter >= 3 and inter / max(1, len(a | b)) >= 0.4:
                srcs.add(j["source"])
        i["sources_count"] = len(srcs)


LINK_ALT = re.compile(r'<link[^>]+type=["\']application/(?:rss|atom)\+xml["\'][^>]*>', re.I)


def discover_feeds(site):
    """Plano B: procura <link rel="alternate" type="application/rss+xml"> na home."""
    try:
        page = fetch(site).decode("utf-8", "replace")
    except Exception:
        return []
    out = []
    for tag in LINK_ALT.findall(page):
        m = re.search(r'href=["\']([^"\']+)', tag)
        if m:
            out.append(urljoin(site, html.unescape(m.group(1))))
    return out[:3]


def fetch_feed(src):
    """Tenta cada URL candidata; se todas falharem, tenta descobrir o feed pela home."""
    errors = []
    tried = list(src["urls"])
    for idx, url in enumerate(tried + [None]):
        if url is None:
            tried_more = [u for u in discover_feeds(src["site"]) if u not in tried]
            for u in tried_more:
                try:
                    return parse_feed(fetch(u)), u, None
                except Exception as exc:
                    errors.append(f"{u}: {type(exc).__name__}")
            break
        try:
            return parse_feed(fetch(url)), url, None
        except Exception as exc:
            errors.append(f"{url}: {type(exc).__name__}: {exc}")
    return None, None, " | ".join(errors)[:300]


def build_items(src, entries, now):
    cutoff = now - timedelta(days=MAX_AGE_DAYS)
    out = []
    for e in sorted(entries, key=lambda x: x["published"] or cutoff, reverse=True):
        if len(out) >= MAX_PER_SOURCE:
            break
        pub = e["published"]
        title = clean_text(e["title"])
        link = canon_link(e["link"] or "")
        if not (title and link.startswith(("http://", "https://")) and pub):
            continue
        if pub < cutoff or pub > now + timedelta(minutes=10):
            continue
        summary = shorten(clean_text(e["summary"] or e["content"]))
        category, kind, urgent_kw = classify(title, summary, e["cats"], src["hint"])
        out.append(dict(
            id=hashlib.sha1(link.encode()).hexdigest()[:12], title=title, summary=summary, link=link,
            image=https_url(e["image"]), source=src["name"], source_url=src["site"],
            published=pub.isoformat(), category=category, kind=kind, urgent_kw=int(urgent_kw)))
    return out


# ---------------------------------------------------------------- banco de dados
SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  id TEXT PRIMARY KEY, title TEXT NOT NULL, summary TEXT, link TEXT NOT NULL UNIQUE, image TEXT,
  source TEXT NOT NULL, source_url TEXT, published TEXT NOT NULL, category TEXT NOT NULL,
  kind TEXT NOT NULL, urgent_kw INTEGER NOT NULL DEFAULT 0, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_items_pub ON items(published DESC);
CREATE TABLE IF NOT EXISTS runs(ts TEXT NOT NULL, source TEXT NOT NULL, ok INTEGER NOT NULL, count INTEGER NOT NULL, url TEXT, error TEXT);
"""


def open_db():
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def save_items(con, items, now):
    ts = now.isoformat()
    con.executemany(
        """INSERT INTO items(id,title,summary,link,image,source,source_url,published,category,kind,urgent_kw,first_seen,last_seen)
           VALUES(:id,:title,:summary,:link,:image,:source,:source_url,:published,:category,:kind,:urgent_kw,:ts,:ts)
           ON CONFLICT(id) DO UPDATE SET title=excluded.title, summary=excluded.summary,
             image=COALESCE(excluded.image, items.image), category=excluded.category, kind=excluded.kind,
             urgent_kw=excluded.urgent_kw, last_seen=excluded.last_seen""",
        [dict(i, ts=ts) for i in items])
    con.execute("DELETE FROM items WHERE published < ?", ((now - timedelta(days=KEEP_DB_DAYS)).isoformat(),))
    con.execute("DELETE FROM runs WHERE ts < ?", ((now - timedelta(days=30)).isoformat(),))
    con.commit()


def load_items(con, now):
    cutoff = (now - timedelta(days=MAX_AGE_DAYS)).isoformat()
    rows = con.execute("SELECT * FROM items WHERE published >= ? ORDER BY published DESC", (cutoff,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["_kw"] = bool(d.pop("urgent_kw"))
        d["image"] = d["image"] or None
        d["urgent"], d["urgent_reason"], d["sources_count"] = False, None, 1
        d.pop("last_seen", None)
        out.append(d)
    return out


def dedupe(items):
    seen_l, seen_t, out = set(), set(), []
    for i in sorted(items, key=lambda x: x["published"], reverse=True):
        t = re.sub(r"[^a-z0-9]+", " ", norm(i["title"])).strip()
        if i["link"] in seen_l or t in seen_t:
            continue
        seen_l.add(i["link"])
        seen_t.add(t)
        out.append(i)
    return out


def flag_urgent(items, now):
    for i in items:
        age = now - datetime.fromisoformat(i["published"])
        i["urgent"], i["urgent_reason"] = False, None
        if i["kind"] == "rumor":
            continue  # rumor nunca vira "urgente": não é fato confirmado
        if i.get("_kw") and age < timedelta(hours=12):
            i["urgent"], i["urgent_reason"] = True, "manchete com termo de última hora"
        elif i.get("sources_count", 1) >= 3 and age < timedelta(hours=6):
            i["urgent"], i["urgent_reason"] = True, f"coberta por {i['sources_count']} fontes"


def tmdb_upcoming():
    key = os.environ.get("TMDB_API_KEY")
    if not key:
        return []
    url = f"https://api.themoviedb.org/3/movie/upcoming?language=pt-BR&region=BR&page=1&api_key={key}"
    try:
        data = json.loads(fetch(url))
    except Exception as exc:
        print(f"[falhou] TMDB: {type(exc).__name__}", file=sys.stderr)  # não imprime a URL (tem a chave)
        return []
    out = []
    for m in data.get("results", [])[:10]:
        if m.get("title") and m.get("release_date"):
            out.append(dict(title=m["title"], date=m["release_date"],
                            link=f"https://www.themoviedb.org/movie/{m['id']}", source="TMDB"))
    return sorted(out, key=lambda x: x["date"])


def main():
    now = datetime.now(timezone.utc)
    con = open_db()
    stats, fresh = [], []
    for src in SOURCES:
        entries, used, err = fetch_feed(src)
        if entries is None:
            stats.append(dict(name=src["name"], site=src["site"], ok=False, count=0, error=err))
            con.execute("INSERT INTO runs VALUES(?,?,?,?,?,?)", (now.isoformat(), src["name"], 0, 0, None, err))
            print(f"[falhou] {src['name']}: {err}", file=sys.stderr)
            continue
        got = build_items(src, entries, now)
        fresh += got
        stats.append(dict(name=src["name"], site=src["site"], ok=True, count=len(got), feed=used))
        con.execute("INSERT INTO runs VALUES(?,?,?,?,?,?)", (now.isoformat(), src["name"], 1, len(got), used, None))
        print(f"[ok] {src['name']}: {len(got)} matérias ({used})")
    if not any(s["ok"] for s in stats):
        con.commit()
        print("Nenhuma fonte respondeu; noticias.json não foi alterado.", file=sys.stderr)
        return 1
    save_items(con, fresh, now)
    items = dedupe(load_items(con, now))
    mark_clusters(items, now)
    flag_urgent(items, now)
    for i in items:
        i.pop("_kw", None)
    items = items[:MAX_ITEMS]
    payload = dict(generated_at=now.isoformat(), sources=stats, estreias=tmdb_upcoming(), items=items)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    total = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    con.close()
    ok = sum(1 for s in stats if s["ok"])
    rum = sum(1 for i in items if i["kind"] == "rumor")
    print(f"{ok}/{len(stats)} fontes no ar · {len(items)} matérias no site ({rum} rumores) · {total} no banco ({DB.name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
