import re
from itertools import chain
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).parents[1]
STORE_SCRIPT = Path("scripts/test_stores.sh")
CI_WORKFLOW = Path(".github/workflows/ci.yml")


@pytest.mark.parametrize("store", ["postgres", "redis"])
def test_the_test_stores_run_one_image_in_the_script_and_in_ci(store: str) -> None:
    # A reference is the name with a tag, a digest or both, or the bare name ending a line outside a URL.
    reference = re.compile(
        rf"(?<![\w.-]){store}(?::\w[\w.-]*(?:@sha256:\w+)?|@sha256:\w+)|(?<![\w./-]){store}(?=[ \t]*$)",
        re.MULTILINE,
    )
    images: dict[Path, set[str]] = {
        file: set(reference.findall((REPOSITORY / file).read_text())) for file in (STORE_SCRIPT, CI_WORKFLOW)
    }

    named = "; ".join(f"{file} names {sorted(found) or f'no {store} image'}" for file, found in images.items())
    assert all(images.values()), named
    assert len(set(chain.from_iterable(images.values()))) == 1, named
