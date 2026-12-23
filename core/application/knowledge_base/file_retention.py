"""How long a file that no card uses is kept. Apart from the service, because the cleanup
runs in the management image, which does not contain the service."""

#: Days an uploaded file waits for its first card.
UNUSED_DAYS = 30

__all__ = ["UNUSED_DAYS"]
