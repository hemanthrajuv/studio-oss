# SPDX-License-Identifier: MIT
"""pytest plugin of the SDK (loaded automatically once studio-plugin-sdk is installed).

Fixtures:
  no_network        the network is blocked for the test; yields the list of attempts
  recorded_http     a factory: `with recorded_http("cassettes/x.json") as rec:` answers httpx from a cassette
"""
from __future__ import annotations

import pytest

from studio_plugin_sdk.testing.netblock import no_network as _no_network
from studio_plugin_sdk.testing.recorded import recorded_http as _recorded_http


@pytest.fixture
def no_network():
    with _no_network() as attempts:
        yield attempts


@pytest.fixture
def recorded_http():
    return _recorded_http
