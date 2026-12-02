"""Verify the TY25 roster and each file without loading an answer early."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

FIXTURES = Path(".cache/tax-calc-bench-ty25/tax_calc_bench/ty25/test_data")
MANIFEST = Path(__file__).parents[1] / "ty25_manifest.json"


@dataclass(frozen=True)
class Fixture:
    directory: Path
    checksums: dict[str, str]

    @property
    def name(self) -> str:
        return self.directory.name

    @property
    def jurisdiction(self) -> str:
        return self.name.split("-")[1]

    def _load(self, name: str) -> bytes:
        content = (self.directory / name).read_bytes()
        if hashlib.sha256(content).hexdigest() != self.checksums[name]:
            raise ValueError(f"Fixture checksum differs for {self.name}/{name}")
        return content

    def input_files(self) -> dict[str, bytes]:
        return {
            Path(name).name: self._load(name)
            for name in self.checksums
            if name.startswith("input/")
        }

    def reference_bytes(self) -> bytes:
        return self._load("output.xml")


def verified_cases(directory: Path) -> list[Fixture]:
    """Verify directory entries. Hash each file when it enters the runner."""
    expected = json.loads(MANIFEST.read_text())
    actual = {path.name for path in directory.iterdir() if path.is_dir()}
    if actual != expected.keys():
        raise ValueError(f"Case roster differs: {sorted(actual ^ expected.keys())}")
    cases = []
    for name, files in sorted(expected.items()):
        case = directory / name
        actual_files = {
            path.relative_to(case).as_posix()
            for path in case.rglob("*")
            if path.is_file()
        }
        if actual_files != files.keys():
            raise ValueError(
                f"File roster differs for {name}: {sorted(actual_files ^ files.keys())}"
            )
        cases.append(Fixture(case, files))
    return cases
