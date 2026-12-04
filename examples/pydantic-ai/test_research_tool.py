"""Exercise the native agent tool-call path without a model or live search."""

import unittest
from contextlib import ExitStack
from unittest.mock import patch

import research_tool
from pydantic import ValidationError
from pydantic_ai import Agent, UnexpectedModelBehavior, models
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import UsageLimits
from research_tool import MAX_QUERY_LENGTH, PublicSearchRequest, search_public_research

from supersearch import SearchResult, product, sources

QUERY = "fictional telescope calibration worksheet"
URL = "https://example.invalid/telescope-calibration"
SOURCES = ("arxiv", "semantic_scholar")


class Catalog:
    def search(self, query, max_results):
        if query != QUERY or max_results != 3:
            raise RuntimeError("The tool changed the host-approved query or bound")
        return [SearchResult("Fictional calibration worksheet", URL, "Synthetic fixture text.")]


class UnavailableCatalog:
    def search(self, query, max_results):
        raise RuntimeError("Synthetic source unavailable")


class EmptyCatalog:
    def search(self, query, max_results):
        return []


class ResearchToolTests(unittest.TestCase):
    def agent_receipt(self, left, right):
        returns = []

        def programmed_model(messages, info):
            tools = {tool.name: tool for tool in info.function_tools}
            tool = tools["search_public_research"]
            self.assertEqual(tool.parameters_json_schema.get("properties", {}), {})
            for part in messages[-1].parts:
                if isinstance(part, ToolReturnPart):
                    returns.append(part.content)
                    return ModelResponse(parts=[TextPart(part.content["status"])])
            return ModelResponse(parts=[ToolCallPart(tool.name, {})])

        source_map = dict(zip(SOURCES, (left, right), strict=True))
        with ExitStack() as offline:
            offline.enter_context(patch.object(models, "ALLOW_MODEL_REQUESTS", False))
            offline.enter_context(patch.object(product, "_source_map", return_value=source_map))
            offline.enter_context(patch.object(sources, "_source_map", return_value=source_map))
            agent = Agent(
                FunctionModel(programmed_model),
                deps_type=PublicSearchRequest,
                tools=[search_public_research],
            )
            result = agent.run_sync(
                "Use the approved public literature search.",
                deps=PublicSearchRequest(approved_query=f" {QUERY} ", sources=SOURCES),
                usage_limits=UsageLimits(request_limit=2, tool_calls_limit=1),
            )
        self.assertEqual(len(returns), 1)
        receipt = returns[0]
        self.assertEqual(result.output, receipt["status"])
        self.assertEqual(set(receipt), {
            "schema_version", "query", "status", "retrieved_at", "execution",
            "cache", "sources", "result_count", "results",
        })
        self.assertEqual(receipt["schema_version"], "supersearch.search.v1")
        self.assertEqual(receipt["query"], QUERY)
        self.assertTrue(receipt["execution"]["deadline_enforced"])
        self.assertEqual(receipt["execution"]["deadline_seconds"], 5)
        return receipt

    def test_duplicate_result_keeps_both_sources(self):
        receipt = self.agent_receipt(Catalog, Catalog)
        self.assertEqual(receipt["status"], "ok")
        self.assertEqual(receipt["result_count"], 1)
        result = receipt["results"][0]
        self.assertEqual(result["url"], URL)
        self.assertEqual(set(result["sources"]), set(SOURCES))

    def test_partial_retains_result_and_source_failure(self):
        receipt = self.agent_receipt(Catalog, UnavailableCatalog)
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(receipt["result_count"], 1)
        self.assertEqual(receipt["results"][0]["sources"], ["arxiv"])
        coverage = {source["name"]: source for source in receipt["sources"]}
        self.assertEqual(coverage["arxiv"]["status"], "completed")
        self.assertEqual(coverage["semantic_scholar"]["status"], "failed")
        self.assertTrue(coverage["semantic_scholar"]["diagnostics"])

    def test_unavailable_is_distinct_from_successful_empty(self):
        unavailable = self.agent_receipt(UnavailableCatalog, UnavailableCatalog)
        empty = self.agent_receipt(EmptyCatalog, EmptyCatalog)
        self.assertEqual(unavailable["status"], "unavailable")
        self.assertEqual(empty["status"], "no_results")
        self.assertEqual(unavailable["results"], [])
        self.assertEqual(empty["results"], [])
        self.assertEqual({s["status"] for s in unavailable["sources"]}, {"failed"})
        self.assertEqual({s["status"] for s in empty["sources"]}, {"completed"})

    def test_rejects_model_supplied_query_before_dispatch(self):
        def model_trying_to_supply_query(messages, info):
            tool = info.function_tools[0]
            return ModelResponse(parts=[ToolCallPart(tool.name, {"query": "unapproved text"})])

        with (
            patch.object(models, "ALLOW_MODEL_REQUESTS", False),
            patch.object(research_tool, "fanout_search") as dispatch,
            self.assertRaises(UnexpectedModelBehavior) as raised,
        ):
            agent = Agent(
                FunctionModel(model_trying_to_supply_query),
                deps_type=PublicSearchRequest,
                tools=[search_public_research],
                retries=0,
            )
            agent.run_sync(
                "Use the approved public literature search.",
                deps=PublicSearchRequest(approved_query=QUERY, sources=SOURCES),
                usage_limits=UsageLimits(request_limit=2, tool_calls_limit=1),
            )
        dispatch.assert_not_called()
        cause = raised.exception.__cause__
        self.assertIsInstance(cause, ValidationError)
        self.assertEqual(cause.errors()[0]["type"], "extra_forbidden")

    def test_operator_input_is_bounded_and_source_selected(self):
        malformed = [
            ("   ", SOURCES),
            ("a" * (MAX_QUERY_LENGTH + 1), SOURCES),
            (QUERY, ()),
            (QUERY, ("arxiv", "arxiv")),
            (QUERY, ("github",)),
        ]
        for query, selected in malformed:
            with self.subTest(query=query, sources=selected), self.assertRaises(ValidationError):
                PublicSearchRequest(approved_query=query, sources=selected)


if __name__ == "__main__":
    unittest.main()
