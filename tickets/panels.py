"""Lets other apps show something above a ticket's conversation, without tickets knowing about them."""

_providers = []


def register(provider):
    """provider(request, ticket) returns (template_name, context), or None when it has nothing to show."""
    if provider not in _providers:
        _providers.append(provider)


def panels_for(request, ticket):
    results = (provider(request, ticket) for provider in _providers)
    return [{"template": result[0], "context": result[1]} for result in results if result]
