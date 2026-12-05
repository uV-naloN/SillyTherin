"""web_search tool: search the internet with the provider chosen in Settings (DuckDuckGo by default)."""

import json

from langchain.tools import ToolRuntime
from langchain_core.tools import ToolException, tool
from pydantic import Field

from sillytherin_agent.agent.tool_kit import NonBlankText, ToolArguments, shorten
from sillytherin_agent.features.web.exceptions import SearchProblem


def step_title(args: dict) -> str:
    return f"Web search: {shorten(str(args.get('query', '')))}"


class WebSearchArguments(ToolArguments):
    query: NonBlankText = Field(description="The search query.")


@tool(
    "web_search",
    args_schema=WebSearchArguments,
    response_format="content_and_artifact",
)
async def web_search(query: str, runtime: ToolRuntime) -> tuple[str, str]:
    """Search the internet. Use it for recent events, facts you are unsure of, or anything that needs a source.

    Returns titles, URLs and short snippets. Snippets can be outdated or partial: use read_page on the best
    results to get the details.
    """
    try:
        results, note = await runtime.context.search.search(query)
    except SearchProblem as problem:
        raise ToolException(problem.message) from None
    shown = "\n".join(f"- [{result['title']}]({result['url']})" for result in results)
    listed = shown or "No results."
    return json.dumps(
        results, ensure_ascii=False
    ), f"{note}\n\n{listed}" if note else listed
