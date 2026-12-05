import pytest
from targets.docker import has_platform


@pytest.mark.parametrize(
    ("loaded", "wanted", "expected"),
    [
        ("arm/v7", "linux/arm/v7", True),
        ("arm64/", "linux/arm64/v8", True),
        ("arm/v7", "linux/arm64", False),
        ("amd64/", "", True),
        ("arm/v7", "linux/arm/v6", False),
    ],
)
def test_has_platform(loaded: str, wanted: str, expected: bool) -> None:
    assert has_platform(loaded, wanted) is expected
