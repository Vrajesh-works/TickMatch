import os
from pathlib import Path

import pytest

from tickmatch_client.replay import find_binary


def pytest_addoption(parser):
    parser.addoption("--tm-binary", default=os.environ.get("TICKMATCH_REPLAY"), help="path to tickmatch_replay")
    parser.addoption("--tm-seeds", type=int, default=int(os.environ.get("TM_SEEDS", "12")), help="regression seeds")
    parser.addoption("--tm-messages", type=int, default=int(os.environ.get("TM_MESSAGES", "20000")))


def pytest_configure(config):
    config.addinivalue_line("markers", "gateway: drives the tickmatch_gateway UDP server (skipped if absent)")
    config.addinivalue_line("markers", "regression: drives the tickmatch_replay binary (skipped if absent)")


@pytest.fixture(scope="session")
def binary(request):
    explicit = request.config.getoption("--tm-binary")
    try:
        return find_binary(Path(explicit) if explicit else None)
    except FileNotFoundError:
        # Walk up from the client dir so `cd client && pytest` finds the repo build.
        repo = Path(__file__).resolve().parents[2]
        for rel in ("build/release/apps/tickmatch_replay", "build/apps/tickmatch_replay"):
            if (repo / rel).exists():
                return repo / rel
        pytest.skip("tickmatch_replay not built; run `make build`")
