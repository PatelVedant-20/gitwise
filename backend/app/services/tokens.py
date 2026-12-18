"""Token estimates. Characters / 4, the same approximation the chunker uses."""


def estimate_tokens(text: str) -> int:
    """A rough token count: at least 1 for any non-empty text."""
    return (len(text) + 3) // 4
