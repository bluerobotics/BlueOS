from typing import Any, Iterator, List

import pytest
from loguru import logger

from ..logs import exception_to_text


@pytest.fixture(name="text_exceptions")
def text_exceptions_fixture() -> Iterator[None]:
    logger.configure(patcher=exception_to_text)
    yield
    logger.configure(patcher=lambda _record: None)


@pytest.fixture(name="records")
def records_fixture(text_exceptions: None) -> Iterator[List[Any]]:  # pylint: disable=unused-argument
    records: List[Any] = []
    handler_id = logger.add(records.append, format="{message}", level="DEBUG")
    yield records
    logger.remove(handler_id)
