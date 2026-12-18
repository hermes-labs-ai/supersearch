from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from supersearch import fanout_search


class SearchPublicTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        query = tool_parameters.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise ValueError("Provide public search terms between 1 and 200 characters.")

        receipt = fanout_search(
            query.strip(), sources=("hn", "arxiv"), max_per_source=3, deadline_seconds=8
        )
        # Transport diagnostics can include request URLs and query strings.
        sources = [
            {key: source[key] for key in ("name", "status", "result_count")}
            for source in receipt["sources"]
        ]
        yield self.create_variable_message("status", receipt["status"])
        yield self.create_variable_message("result_count", receipt["result_count"])
        yield self.create_variable_message("sources", sources)
        yield self.create_variable_message("results", receipt["results"])
