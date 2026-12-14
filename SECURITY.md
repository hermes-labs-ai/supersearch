# Security Policy

## Reporting a vulnerability

If you believe you have found a security issue in SuperSearch, please report it
privately by email to **roli@hermes-labs.ai**. Do not open a public issue for
security-sensitive reports.

Please include, where possible:

- a description of the issue and its impact,
- the version or commit affected, and
- a description of the conditions needed to observe it, with secrets and private data removed.

Check the [latest PyPI release](https://pypi.org/project/hermes-supersearch/)
or the current plugin revision when reporting an issue. Reports about older
versions are also welcome. Responses are best effort.

## Scope notes

SuperSearch runs locally and sends queries to the selected providers, including
when no paid API key is required. Optional sources can read user-supplied
credentials such as `GITHUB_TOKEN`. Results, snippets, URLs, and fetched pages
are untrusted input. See the [privacy and network model](docs/PRIVACY-COST.md)
for page fetching, optional model endpoints, and local storage. Keep credentials
out of queries, receipts, issues, and vulnerability reports.
