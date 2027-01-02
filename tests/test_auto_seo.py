import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import auto_seo


def article(article_id, title, slug, content="<p>News content</p>"):
    return {
        "id": article_id,
        "title": title,
        "slug": slug,
        "content": content,
        "published_at": "2026-12-31T12:00:00Z",
    }


class AutoSeoTests(unittest.TestCase):
    def test_filters_junk_empty_and_duplicate_articles(self):
        articles = [
            article("1", "Global AI report", "global-ai-report"),
            article("2", "A second title", "global-ai-report"),
            article("3", "Global AI report", "another-slug"),
            article("4", "Test article", "test-article"),
            article("5", "Useful article", "welcome-in-my-website"),
            article("6", "Empty article", "empty-article", ""),
            article("7", "Check this article", "check-this-article"),
        ]

        result = auto_seo.deduplicate_articles(articles)

        self.assertEqual([item["id"] for item in result], ["1"])

    def test_slugify_uses_ascii_and_article_id_fallback(self):
        hindi_article = article("42", "हिंदी समाचार", "hnd-smchr")
        latin_article = article("43", "Café technology", "")

        self.assertEqual(auto_seo.article_values(hindi_article)["slug"], "ai-news-42")
        self.assertEqual(auto_seo.article_values(latin_article)["slug"], "cafe-technology")
        self.assertTrue(auto_seo.article_values(hindi_article)["canonical"].isascii())

    def test_article_has_seo_schema_smartlink_and_four_related_links(self):
        current = article("1", "Current AI report", "current-ai-report")
        related = [
            article(str(index), f"Related report {index}", f"related-report-{index}")
            for index in range(2, 7)
        ]
        with patch.dict(
            os.environ,
            {
                "MONETAG_VIGNETTE_ID": "vignette-zone",
                "MONETAG_INPAGE_ID": "inpage-zone",
                "MONETAG_SMARTLINK_URL": "https://example.com/featured-tool",
            },
        ):
            rendered = auto_seo.render_article(current, related)

        self.assertIn("<title>Current AI report</title>", rendered)
        self.assertIn('<link rel="canonical"', rendered)
        self.assertIn('property="og:title"', rendered)
        self.assertIn('"@type": "NewsArticle"', rendered)
        schema = rendered.split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(schema)["@type"], "NewsArticle")
        self.assertIn("https://example.com/featured-tool", rendered)
        self.assertIn("MONETAG_VIGNETTE_HEAD: MONETAG_VIGNETTE_ID=vignette-zone", rendered)
        self.assertIn("MONETAG_INPAGE_BODY: MONETAG_INPAGE_ID=inpage-zone", rendered)
        self.assertEqual(rendered.count("<li><a "), 4)

    def test_rejects_non_http_smartlink_url(self):
        with patch.dict(os.environ, {"MONETAG_SMARTLINK_URL": "javascript:alert(1)"}):
            with self.assertRaises(ValueError):
                auto_seo.smartlink_url()

    def test_sitemap_omits_duplicate_article_urls(self):
        article_one = article("1", "First title", "shared-slug")
        article_two = article("2", "Second title", "shared-slug")

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "sitemap.xml"
            with patch.object(auto_seo, "Path", lambda _: output):
                auto_seo.generate_sitemap([article_one, article_two])
            sitemap = output.read_text(encoding="utf-8")

        self.assertEqual(sitemap.count("/news/shared-slug.html"), 1)

    def test_homepage_writes_static_cards_and_replaces_ad_slot_markers(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = {
                "index.html": Path(directory) / "index.html",
                "news-index.json": Path(directory) / "news-index.json",
            }
            paths["index.html"].write_text(
                "<!-- STATIC_NEWS_START -->old<!-- STATIC_NEWS_END -->"
                "<!-- MONETAG_VIGNETTE_HEAD --><!-- MONETAG_INPAGE_BODY -->",
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {
                    "MONETAG_VIGNETTE_ID": "vignette-zone",
                    "MONETAG_INPAGE_ID": "inpage-zone",
                },
            ), patch.object(auto_seo, "Path", lambda name: paths[name]):
                auto_seo.update_homepage([article("7", "Latest global story", "latest-global-story")])

            homepage = paths["index.html"].read_text(encoding="utf-8")

        self.assertIn('href="/rasu/news/latest-global-story.html"', homepage)
        self.assertIn("Latest global story", homepage)
        self.assertIn("MONETAG_VIGNETTE_ID=vignette-zone", homepage)
        self.assertIn("MONETAG_INPAGE_ID=inpage-zone", homepage)
        self.assertNotIn("Loading...", homepage)


if __name__ == "__main__":
    unittest.main()
