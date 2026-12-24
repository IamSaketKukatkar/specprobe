import pytest

from specprobe.demo_server import DemoServer, demo_spec
from specprobe.loader import load_spec


@pytest.fixture(scope="session")
def demo():
    """The demo description, parsed once."""
    return load_spec(demo_spec())


@pytest.fixture()
def correct_server():
    with DemoServer() as server:
        yield server
