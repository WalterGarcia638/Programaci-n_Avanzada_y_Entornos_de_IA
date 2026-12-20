import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from analista.partes import cargar_partes


@pytest.fixture(scope="session")
def partes():
    return cargar_partes()
