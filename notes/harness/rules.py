"""Reference decisions. Run the independent exercise in harness/start first."""


def select(approved, requested):
    revision = approved["spec_rev"]
    if requested is not None and requested != revision:
        return None
    return revision


def allow_read(remaining, seen):
    return remaining > 0 and not seen


def allow_send(expected, observed):
    return expected == observed
