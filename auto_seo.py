#!/usr/bin/env python3
"""
Generate static article pages, homepage article cards, and sitemap.xml from Supabase.

Requires:
  SUPABASE_URL  - for example https://project.supabase.co
  SUPABASE_KEY  - a Supabase publishable/anon key (read-only news access recommended)
"""

import html
import json
import logging
import os
import re
import sys
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

import requests


BASE_URL = "https://themoonr4.github.io/rasu"
NEWS_DIR = Path("news")
PAGE_SIZE = 1000
PUBLISH_VALUES = ("published", "approved")

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
log = logging.getLogger("auto-seo")


class ArticleHTMLSanitizer(HTMLParser):
    ALLOWED_TAGS = {
        "p", "br", "b", "strong", "i", "em", "u", "ul", "ol", "li",
        "blockquote", "h2", "h3", "h4", "a", "img", "figure",
        "figcaption", "div", "span",
    }
    ALLOWED_ATTRS = {
        "a": {"href", "title", "rel"},
        "img": {"src", "alt", "title", "width", "height", "loading"},
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag not in self.ALLOWED_TAGS:
            return
        safe_attrs = []
        for name, value in attrs:
            name = name.lower()
            if name not in self.ALLOWED_ATTRS.get(tag, set()) or value is None:
                continue
            if name == "href" and urlsplit(value).scheme not in ("", "http", "https"):
                continue
            if name == "src" and urlsplit(value).scheme not in ("", "http", "https"):
                continue
            if name == "rel":
                value = "noopener noreferrer"
            safe_attrs.append(f'{name}="{html.escape(value, quote=True)}"')
        attr_text = (" " + " ".join(safe_attrs)) if safe_attrs else ""
        if tag == "a" and " rel=" not in attr_text:
            attr_text += ' rel="noopener noreferrer"'
        self.parts.append(f"<{tag}{attr_text}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in ("br", "img"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.ALLOWED_TAGS and tag not in ("br", "img"):
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        self.parts.append(html.escape(data))

    def handle_entityref(self, name):
        self.parts.append(f"&amp;{name};")

    def handle_charref(self, name):
        self.parts.append(f"&#{name};")


def sanitize_html(value):
    if not value:
        return ""
    parser = ArticleHTMLSanitizer()
    parser.feed(str(value))
    parser.close()
    return "".join(parser.parts)


def clean_text(value, limit=0):
    if value is None:
        return ""
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text[:limit] if limit else text


def strip_html(value):
    if not value:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(value))
    return clean_text(html.unescape(text))


def slugify(value, fallback):
    value = html.unescape(str(value or "")).lower()
    value = re.sub(r"[^\w\s-]", "", value, flags=re.UNICODE)
    value = re.sub(r"[-\s]+", "-", value).strip("-")
    return value[:100] or fallback


def iso_date(value):
    if not value:
        return datetime.now(timezone.utc).isoformat()
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.isoformat()
    except (TypeError, ValueError):
        return str(value)


def sitemap_date(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.date().isoformat()
    except (TypeError, ValueError):
        return date.today().isoformat()


def field(article, *names, default=""):
    for name in names:
        if article.get(name) not in (None, ""):
            return article[name]
    return default


def supabase_fetch(supabase_url, supabase_key):
    headers = {
        "apikey": supabase_key,
        "Authorization": f"Bearer {supabase_key}",
        "Accept": "application/json",
    }

    for status_field in ("status", "review_status"):
        articles = []
        for published_value in PUBLISH_VALUES:
            offset = 0
            while True:
                params = (
                    f"select=*"
                    f"&{status_field}=eq.{published_value}"
                    f"&order=published_at.desc"
                    f"&limit={PAGE_SIZE}&offset={offset}"
                )
                url = f"{supabase_url.rstrip('/')}/rest/v1/news?{params}"
                response = requests.get(url, headers=headers, timeout=30)
                if response.status_code == 400:
                    break
                response.raise_for_status()
                rows = response.json()
                if not isinstance(rows, list):
                    raise RuntimeError("Supabase returned an unexpected response")
                articles.extend(rows)
                if len(rows) < PAGE_SIZE:
                    break
                offset += PAGE_SIZE
            if articles:
                break

        if articles:
            unique = {}
            for article in articles:
                if article.get("id") is not None:
                    unique[str(article["id"])] = article
            return list(unique.values())

    raise RuntimeError(
        "No published articles were returned. Verify that the news table has "
        "a `status` or `review_status` column and that Supabase RLS permits reads."
    )


def article_values(article):
    title = clean_text(field(article, "seo_title", "ai_title", "title"), 160)
    if not title:
        title = "THE MOON News"
    body = field(article, "content", "body", "description", default="")
    summary = clean_text(
        strip_html(field(article, "seo_description", "ai_summary", "summary", "excerpt", default=strip_html(body))),
        320,
    )
    if not summary:
        summary = strip_html(body)[:320]
    image = clean_text(field(article, "image_url", "og_image", "image", default=""), 2000)
    if image and not urlsplit(image).scheme:
        image = BASE_URL + "/" + image.lstrip("/")
    if not image:
        image = BASE_URL + "/og-image.jpg"
    date_published = field(article, "published_at", "created_at", "date", default="")
    date_modified = field(article, "updated_at", "modified_at", "published_at", "created_at", default=date_published)
    category = clean_text(field(article, "category", "category_name", default="News"), 100)
    author = clean_text(field(article, "author", "author_name", "publisher", default="THE MOON"), 100)
    article_id = str(field(article, "id", default="article"))
    slug_source = field(article, "slug", "seo_slug", default=title)
    slug = slugify(slug_source, f"article-{article_id}")
    canonical = f"{BASE_URL}/news/{slug}.html"
    return {
        "id": article_id,
        "title": title,
        "description": summary,
        "body": sanitize_html(body),
        "image": image,
        "published": iso_date(date_published),
        "modified": iso_date(date_modified),
        "category": category,
        "author": author,
        "slug": slug,
        "canonical": canonical,
    }


ARTICLE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <meta name="description" content="{description}">
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1">
  <meta name="author" content="{author}">
  <link rel="canonical" href="{canonical}">

  <meta property="og:type" content="article">
  <meta property="og:site_name" content="THE MOON">
  <meta property="og:locale" content="en_US">
  <meta property="og:url" content="{canonical}">
  <meta property="og:title" content="{title}">
  <meta property="og:description" content="{description}">
  <meta property="og:image" content="{image}">
  <meta property="article:published_time" content="{published}">
  <meta property="article:modified_time" content="{modified}">
  <meta property="article:section" content="{category}">

  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{title}">
  <meta name="twitter:description" content="{description}">
  <meta name="twitter:image" content="{image}">

  <!-- MONETAG_VIGNETTE_HEAD -->

  <script type="application/ld+json">
{json_ld}
  </script>

  <style>
    :root {{color-scheme:light dark;--ink:#172033;--muted:#667085;--accent:#d97706}}
    * {{box-sizing:border-box}}
    body {{margin:0;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#f7f8fa;color:var(--ink);line-height:1.75}}
    header,main,footer {{max-width:820px;margin:auto;padding:16px}}
    header {{padding-bottom:0}}
    header a {{color:var(--ink);font-weight:800;text-decoration:none}}
    .category {{color:#b45309;font-weight:800;text-transform:uppercase;font-size:.82rem}}
    h1 {{font-size:clamp(2rem,6vw,3.2rem);line-height:1.12;margin:.35em 0}}
    .meta {{color:var(--muted)}}
    .hero {{width:100%;max-height:460px;object-fit:cover;border-radius:16px;margin:18px 0}}
    article {{font-size:1.08rem}}
    article img {{max-width:100%;height:auto;border-radius:12px}}
    article a {{color:#2563eb}}
    .smartlink {{display:block;margin:30px 0;padding:18px;border-radius:14px;text-align:center;
      background:#0f172a;color:#fff;text-decoration:none;font-weight:800;border:2px solid #f59e0b}}
    footer {{color:var(--muted);text-align:center}}
  </style>
</head>
<body>
  <header><a href="{base_url}/" aria-label="THE MOON homepage">THE MOON</a></header>
  <main>
    <span class="category">{category}</span>
    <h1>{title}</h1>
    <p class="meta">By {author} · <time datetime="{published_iso}">{published_human}</time></p>
    {image_html}
    <article>
      {body}
    </article>

    <!-- MONETAG_SMARTLINK CTA -->
    <a class="smartlink" href="MONETAG_SMARTLINK_URL" target="_blank" rel="sponsored noopener noreferrer">
      Read Full Story / Try AI Tool
    </a>

    <!-- MONETAG_INPAGE_BODY -->
  </main>
  <footer>© {year} THE MOON</footer>
</body>
</html>
"""


def render_article(article):
    values = article_values(article)
    json_ld = {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": values["title"][:110],
        "description": values["description"],
        "image": [values["image"]],
        "datePublished": values["published"],
        "dateModified": values["modified"],
        "author": {"@type": "Person", "name": values["author"]},
        "publisher": {
            "@type": "Organization",
            "name": "THE MOON",
            "logo": {"@type": "ImageObject", "url": BASE_URL + "/icon-192.png"},
        },
        "mainEntityOfPage": {"@type": "WebPage", "@id": values["canonical"]},
        "articleSection": values["category"],
    }
    human_date = date.today().strftime("%B %d, %Y")
    try:
        human_date = datetime.fromisoformat(values["published"].replace("Z", "+00:00")).strftime("%B %d, %Y")
    except (TypeError, ValueError):
        pass

    replacements = {
        **values,
        "title": html.escape(values["title"], quote=True),
        "description": html.escape(values["description"], quote=True),
        "author": html.escape(values["author"], quote=True),
        "category": html.escape(values["category"], quote=True),
        "canonical": html.escape(values["canonical"], quote=True),
        "image": html.escape(values["image"], quote=True),
        "published": html.escape(values["published"], quote=True),
        "modified": html.escape(values["modified"], quote=True),
        "published_iso": html.escape(values["published"], quote=True),
        "published_human": human_date,
        "base_url": BASE_URL,
        "year": str(datetime.now().year),
        "image_html": (
            f'<img class="hero" src="{html.escape(values["image"], quote=True)}" '
            f'alt="{html.escape(values["title"], quote=True)}" width="1200" height="675">'
        ),
        "json_ld": json.dumps(json_ld, ensure_ascii=False, indent=2),
    }
    return ARTICLE_TEMPLATE.format(**replacements)


def static_pages():
    return [
        ("/", "daily", "1.0"),
        ("/study.html", "weekly", "0.8"),
        ("/freelance.html", "weekly", "0.8"),
        ("/vacancy.html", "weekly", "0.8"),
        ("/about.html", "monthly", "0.6"),
        ("/contact.html", "monthly", "0.6"),
        ("/privacy.html", "monthly", "0.5"),
    ]


def generate_sitemap(news):
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    today = date.today().isoformat()
    for path, changefreq, priority in static_pages():
        parts.extend([
            "  <url>",
            f"    <loc>{xml_escape(BASE_URL + path)}</loc>",
            f"    <lastmod>{today}</lastmod>",
            f"    <changefreq>{changefreq}</changefreq>",
            f"    <priority>{priority}</priority>",
            "  </url>",
        ])
    for article in news:
        values = article_values(article)
        parts.extend([
            "  <url>",
            f"    <loc>{xml_escape(values['canonical'])}</loc>",
            f"    <lastmod>{xml_escape(sitemap_date(field(article, 'updated_at', 'published_at', 'created_at')))}</lastmod>",
            "    <changefreq>daily</changefreq>",
            "    <priority>0.8</priority>",
            "  </url>",
        ])
    parts.append("</urlset>")
    Path("sitemap.xml").write_text("\n".join(parts) + "\n", encoding="utf-8")


def update_homepage(news):
    cards = []
    for article in news[:30]:
        values = article_values(article)
        image = html.escape(values["image"], quote=True)
        title = html.escape(values["title"], quote=True)
        description = html.escape(values["description"], quote=True)
        cards.append(
            f'''          <article class="news-card">
            <a href="/rasu/news/{html.escape(values["slug"], quote=True)}.html">
              <img src="{image}" alt="{title}" width="400" height="225" loading="lazy">
              <span class="news-cat">{html.escape(values["category"], quote=True)}</span>
              <h2 class="news-title">{title}</h2>
              <p class="news-excerpt">{description}</p>
            </a>
          </article>'''
        )
    block = "<!-- STATIC_NEWS_START -->\n" + "\n".join(cards) + "\n        <!-- STATIC_NEWS_END -->"
    if not cards:
        block = "<!-- STATIC_NEWS_START -->\n          <p>No published news yet.</p>\n        <!-- STATIC_NEWS_END -->"

    index_path = Path("index.html")
    source = index_path.read_text(encoding="utf-8")
    source = re.sub(
        r"<!-- STATIC_NEWS_START -->.*?<!-- STATIC_NEWS_END -->",
        block,
        source,
        flags=re.DOTALL,
    )
    index_path.write_text(source, encoding="utf-8")

    manifest = [
        {
            "title": article_values(article)["title"],
            "description": article_values(article)["description"],
            "url": article_values(article)["canonical"],
            "slug": article_values(article)["slug"],
            "image": article_values(article)["image"],
            "published_at": article_values(article)["published"],
            "category": article_values(article)["category"],
        }
        for article in news
    ]
    Path("news-index.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main():
    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_KEY")
    if not supabase_url or not supabase_key:
        raise SystemExit("SUPABASE_URL and SUPABASE_KEY environment variables are required")

    log.info("Fetching published news from Supabase")
    news = supabase_fetch(supabase_url, supabase_key)
    news.sort(
        key=lambda item: iso_date(field(item, "published_at", "created_at")),
        reverse=True,
    )

    NEWS_DIR.mkdir(parents=True, exist_ok=True)
    active_slugs = set()
    for article in news:
        values = article_values(article)
        active_slugs.add(values["slug"])
        output = NEWS_DIR / f"{values['slug']}.html"
        output.write_text(render_article(article), encoding="utf-8")
        log.info("Generated %s", output)

    for stale_file in NEWS_DIR.glob("*.html"):
        if stale_file.stem not in active_slugs:
            stale_file.unlink()
            log.info("Removed stale %s", stale_file)

    generate_sitemap(news)
    update_homepage(news)
    log.info("Generated %d article pages and sitemap.xml", len(news))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Auto SEO failed: %s", exc)
        sys.exit(1)
