from dify_plugin import ToolProvider


class SuperSearchProvider(ToolProvider):
    def _validate_credentials(self, credentials: dict) -> None:
        """Both public APIs work without credentials."""
