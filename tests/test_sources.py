import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
import sources

URL = "https://example.org/pricing"
SECRET = "dummy-test-credential"


class Sources(unittest.TestCase):
    def setUp(self):
        self.https = self.enterContext(
            patch.object(sources.http.client, "HTTPSConnection")
        )
        self.connection = self.https.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.enterContext(patch.dict(os.environ, {}, clear=True))

    def request(self, provider, host, data, limit=2):
        os.environ[sources.KEYS[provider]] = SECRET
        self.response.read.return_value = json.dumps(data).encode()
        rows = sources.collect(provider, "public prices", [URL], limit)
        self.https.assert_called_once_with(
            host, timeout=75 if provider == "apify" else 30
        )
        self.connection.request.assert_called_once()
        self.connection.close.assert_called_once()
        call = self.connection.request.call_args
        method, path = call.args
        self.assertEqual(method, "POST")
        self.assertNotIn(SECRET, path)
        self.assertNotIn(SECRET.encode(), call.kwargs["body"])
        headers = call.kwargs["headers"]
        if provider == "apify":
            self.assertEqual(headers["Authorization"], "Bearer " + SECRET)
        else:
            self.assertEqual(headers["X-API-Key"], SECRET)
        return rows, path, json.loads(call.kwargs["body"])

    def test_exa(self):
        result = {
            "url": URL + "?utm_source=ad#team",
            "title": " Team\nplan ",
            "highlights": ["Starts at $19", "Per seat"],
            "publishedDate": "2026-04-06T00:00:00Z",
        }
        data = {"results": [result, {"url": URL + "/other", "text": "extra"}]}
        rows, path, body = self.request("exa", "api.exa.ai", data, limit=1)
        self.assertEqual(path, "/search")
        self.assertEqual(
            body,
            {
                "query": "public prices",
                "numResults": 1,
                "contents": {"highlights": True},
            },
        )
        self.assertEqual(
            rows,
            [
                {
                    "url": URL,
                    "title": "Team plan",
                    "text": "Starts at $19 … Per seat",
                    "published": result["publishedDate"],
                }
            ],
        )

    def test_parallel(self):
        page = {
            "url": URL,
            "title": None,
            "excerpts": ["Free plan"],
            "publish_date": "2026-01-03",
        }
        data = {"results": [{}, {"url": "file:///etc/passwd", "text": "bad"}, page]}
        rows, path, body = self.request("parallel", "api.parallel.ai", data)
        self.assertEqual(path, "/v1/search")
        self.assertEqual(
            body,
            {
                "search_queries": ["public prices"],
                "advanced_settings": {"max_results": 2},
            },
        )
        self.assertEqual(
            rows,
            [
                {
                    "url": URL,
                    "title": "example.org",
                    "text": "Free plan",
                    "published": "2026-01-03",
                }
            ],
        )

    def test_apify(self):
        self.response.status = 201
        page = {
            "url": URL,
            "crawl": {"loadedUrl": URL},
            "metadata": {"title": "Cost"},
            "text": "x" * 5000,
        }
        rows, path, body = self.request("apify", "api.apify.com", [page])
        self.assertTrue(
            path.startswith(
                "/v2/actors/apify~website-content-crawler/run-sync-get-dataset-items?"
            )
        )
        self.assertIn("timeout=60", path)
        self.assertIn("maxTotalChargeUsd=1", path)
        self.assertEqual(body["startUrls"], [{"url": URL}])
        self.assertEqual(body["crawlerType"], "cheerio")
        self.assertEqual(body["maxCrawlDepth"], 0)
        self.assertEqual(body["maxResults"], 1)
        self.assertEqual(body["maxCrawlPages"], 1)
        self.assertTrue(body["respectRobotsTxtFile"])
        self.assertEqual(rows, [{"url": URL, "title": "Cost", "text": "x" * 4000}])

    def test_tinyfetch(self):
        page = {
            "url": URL,
            "final_url": URL,
            "title": "Plans",
            "published_date": "2026-04-01",
            "text": "$5 per month",
        }
        redirected = dict(page, final_url="https://different.example.org/")
        data = {"results": [redirected, page], "errors": []}
        rows, path, body = self.request("tinyfish", "api.fetch.tinyfish.ai", data)
        self.assertEqual(path, "/")
        self.assertEqual(body, {"urls": [URL], "ttl": 0, "per_url_timeout_ms": 20000})
        self.assertEqual(
            rows,
            [
                {
                    "url": URL,
                    "title": "Plans",
                    "published": "2026-04-01",
                    "text": "$5 per month",
                }
            ],
        )

    def test_missing_credentials_and_invalid_input_never_request(self):
        for name, key in sources.KEYS.items():
            with self.subTest(provider=name), self.assertRaisesRegex(RuntimeError, key):
                sources.collect(name, "prices", [URL], 1)
        for args in [
            ("custom", "prices", [], 1),
            ("exa", "", [], 1),
            ("exa", "prices", [], 0),
            ("parallel", "prices", [], 11),
            ("apify", "", [], 1),
            ("tinyfish", "", [URL, URL + "/2"], 1),
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                sources.collect(*args)
        self.https.assert_not_called()

    def test_public_url(self):
        self.assertEqual(
            sources.public_url("https://EXAMPLE.org:443/item?id=1&fbclid=2#here"),
            "https://example.org/item?id=1",
        )
        for url in (
            "http://example.org",
            "https://localhost/",
            "https://127.1/",
            "https://0x7f.0.0.1",
            "https://[::1]/",
            "https://user:secret@example.org",
            "https://host.local/",
            "https://host.internal",
            URL + "?api%5Fkey=secret",
            "https://example.org:8443/",
            "https://example.org\n/",
            URL + "?token=q",
            "https://example.org\\@127.0.0.1/",
            "https://%31%32%37.0.0.1/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                sources.collect("apify", "", [url], 1)
        self.https.assert_not_called()

    def test_failures_do_not_retry_or_disclose_data(self):
        os.environ["TINYFISH_API_KEY"] = SECRET
        for status, raw, reason in [
            (302, b"", "HTTP 302"),
            (401, SECRET.encode(), "HTTP 401"),
            (200, b"x" * 4_000_001, "too large"),
            (200, json.dumps({"results": [SECRET]}).encode(), "contains credentials"),
            (200, b"bad JSON", "invalid JSON"),
            (200, b"[]", "invalid results"),
            (200, b'{"results":[],"errors":[{}]}', "no usable public evidence"),
        ]:
            self.connection.reset_mock()
            self.response.status = status
            self.response.read.return_value = raw
            with (
                self.subTest(status=status, reason=reason),
                self.assertRaisesRegex(RuntimeError, reason) as error,
            ):
                sources.collect("tinyfish", "", [URL], 1)
            self.assertNotIn(SECRET, str(error.exception))
            self.connection.request.assert_called_once()
            self.connection.close.assert_called_once()
        self.connection.request.side_effect = TimeoutError(SECRET)
        with self.assertRaisesRegex(RuntimeError, "^tinyfish connection failed$"):
            sources.collect("tinyfish", "", [URL], 1)
