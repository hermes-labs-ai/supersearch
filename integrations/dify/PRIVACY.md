# SuperSearch privacy

Use public search terms only. By running this tool you send the search terms
to both [Algolia](https://www.algolia.com/policies/privacy/) for Hacker News
search and [arXiv](https://info.arxiv.org/help/policies/privacy_policy.html)
for research papers. Both receive search terms derived from the input and
connection metadata such as the plugin host's IP address, time and request
headers. Each service may log requests according to its linked policy.
Exclude personal data, secrets and confidential information from queries.

Search results can include public usernames or names in titles and snippets.
The plugin returns these results, URLs, counts and source status to Dify.
The tool has no persistent store, query cache or analytics. On a network
failure, the SuperSearch library can write diagnostic messages containing
the request URL and search terms to the plugin runtime's standard error.
Dify, its plugin SDK, debugging tools, network infrastructure and any later
workflow nodes may log or retain inputs and outputs. Review those settings
before enabling the tool. No query is sent to a Hermes Labs service.

Contact roli@hermes-labs.ai for plugin questions.
