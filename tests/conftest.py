"""Options and markers every test can use."""

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-transcripts",
        action="store_true",
        help="write what each scenario recorded over its committed transcript, not compare",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "guarantees(*ids): the protocol guarantees (G1, G2…) a scenario demonstrates"
    )
