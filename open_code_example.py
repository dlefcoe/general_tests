"""A simple hello world module."""


def hello(name: str = "world") -> str:
    """Return a greeting for the given name."""
    return f"Hello, {name}!"


if __name__ == "__main__":
    print(hello())
