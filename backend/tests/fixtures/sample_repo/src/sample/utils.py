def helper(value):
    return str(value)


def _private():
    import sample.sub.helpers  # function-level import still counts
    return sample.sub.helpers
