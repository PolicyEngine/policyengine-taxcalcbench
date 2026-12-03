import pytest

from taxcalcbench_pe.ty25.corpus import FIXTURES


@pytest.fixture(scope="session")
def fixture_root():
    if not FIXTURES.is_dir():
        pytest.skip("TY25 cache is absent; run scripts/fetch-ty25.sh")
    return FIXTURES
