"""Run directly with the Dify plugin dependencies installed."""

import unittest
from unittest.mock import Mock, patch

from dify.tools.search_public import SearchPublicTool
from dify_plugin.entities.tool import ToolRuntime


class SearchPublicTest(unittest.TestCase):
    def setUp(self):
        runtime = ToolRuntime(credentials={}, user_id=None, session_id=None)
        self.tool = SearchPublicTool(runtime=runtime, session=Mock())

    def invoke(self, query):
        return {
            msg.message.variable_name: msg.message.variable_value
            for msg in self.tool.invoke({"query": query})
        }

    @patch("dify.tools.search_public.fanout_search")
    def test_rejects_invalid_terms_before_search(self, search):
        for value in (None, 3, " ", "x" * 201):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.invoke(value)
        search.assert_not_called()

    @patch("dify.tools.search_public.fanout_search")
    def test_fixed_sources_and_partial_coverage(self, search):
        hit = {"url": "https://arxiv.org/abs/1706.03762", "sources": ["arxiv"]}
        search.return_value = {
            "query": "transformer",
            "status": "partial",
            "result_count": 1,
            "results": [hit],
            "sources": [
                {
                    "name": "hn",
                    "status": "failed",
                    "result_count": 0,
                    "diagnostics": ["detail"],
                },
                {
                    "name": "arxiv",
                    "status": "completed",
                    "result_count": 1,
                    "diagnostics": [],
                },
            ],
        }
        output = self.invoke(" transformer ")
        search.assert_called_once_with(
            "transformer", sources=("hn", "arxiv"), max_per_source=3, deadline_seconds=8
        )
        self.assertEqual(
            output,
            {
                "status": "partial",
                "result_count": 1,
                "results": [hit],
                "sources": [
                    {"name": "hn", "status": "failed", "result_count": 0},
                    {"name": "arxiv", "status": "completed", "result_count": 1},
                ],
            },
        )

    @patch("requests.get", side_effect=OSError("transport detail"))
    def test_both_services_unavailable(self, get):
        output = self.invoke("x" * 200)
        self.assertEqual(output["status"], "unavailable")
        self.assertEqual(output["results"], [])
        self.assertNotIn("transport detail", str(output))


if __name__ == "__main__":
    unittest.main()
