"""`RoutingLLMClient`: one `LLMClient` over several, chosen by the call's role."""

from collections.abc import Mapping

from hw_checker.domain.errors import LLMError
from hw_checker.ports.llm import LLMClient, OutputT, TokenUsage


class RoutingLLMClient:
    """Dispatches every call to the client of the provider its role is routed to.

    It knows only the `LLMClient` port: `clients` maps a provider name to its client, and
    `role_providers` maps a role to a provider name. Replies and usage pass through
    unchanged. It does not own the clients, so whoever opened them closes them.
    """

    def __init__(self, clients: Mapping[str, LLMClient], role_providers: Mapping[str, str]) -> None:
        missing = sorted(set(role_providers.values()) - set(clients))
        if missing:
            raise LLMError(f"No LLM client was given for the providers: {', '.join(missing)}.")
        self._clients = dict(clients)
        self._role_providers = dict(role_providers)

    def complete(self, role: str, prompt: str, output_type: type[OutputT]) -> OutputT:
        """See `LLMClient.complete`.

        Raises:
            LLMError: the role is not routed, or the provider's client failed.
        """
        return self._client_of(role).complete(role, prompt, output_type)

    def complete_with_usage(
        self, role: str, prompt: str, output_type: type[OutputT]
    ) -> tuple[OutputT, TokenUsage]:
        """See `LLMClient.complete_with_usage`.

        Raises:
            LLMOutputError: the model answered, but the reply could not be parsed.
            LLMError: the role is not routed, or the provider's client failed.
        """
        return self._client_of(role).complete_with_usage(role, prompt, output_type)

    def _client_of(self, role: str) -> LLMClient:
        provider = self._role_providers.get(role)
        if provider is None:
            raise LLMError(f"No model is configured for the LLM role '{role}'.")
        return self._clients[provider]
