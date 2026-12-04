"""Expose a bounded, operator-approved SuperSearch receipt to a Pydantic AI agent."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from pydantic_ai import RunContext

from supersearch import fanout_search

PublicResearchSource = Literal["arxiv", "semantic_scholar"]
MAX_QUERY_LENGTH = 240
MAX_PER_SOURCE = 3
DEADLINE_SECONDS = 5


class PublicSearchRequest(BaseModel):
    """A public query and sources explicitly chosen by the host for this run."""

    model_config = ConfigDict(frozen=True)

    approved_query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_LENGTH)
    ]
    sources: Annotated[tuple[PublicResearchSource, ...], Field(min_length=1, max_length=2)]

    @field_validator("sources")
    @classmethod
    def require_unique_sources(cls, value: tuple[PublicResearchSource, ...]):
        if len(set(value)) != len(value):
            raise ValueError("Select each public source at most once")
        return value


def search_public_research(ctx: RunContext[PublicSearchRequest]) -> dict[str, Any]:
    """Run the host-approved public literature query and return its search receipt.

    Check source coverage before using the snippets as leads. A partial or
    unavailable receipt cannot establish that further relevant results are absent.
    """
    return fanout_search(
        ctx.deps.approved_query,
        sources=ctx.deps.sources,
        max_per_source=MAX_PER_SOURCE,
        deadline_seconds=DEADLINE_SECONDS,
    )
