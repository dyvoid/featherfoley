"""The installed package's version."""

from importlib.metadata import PackageNotFoundError, version


def package_version() -> str:
    """The installed package's version; "0+unknown" in a source tree never installed."""
    try:
        return version("featherfoley")
    except PackageNotFoundError:
        return "0+unknown"
