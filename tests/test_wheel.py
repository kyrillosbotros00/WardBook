"""Check the package built from the container's allowed files."""

import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile


def test_wheel_assets(tmp_path):
    """Build with only the allowlisted inputs and check all runtime assets."""
    root = Path(__file__).resolve().parents[1]
    for rule in (root / ".dockerignore").read_text().splitlines():
        if rule.startswith("!"):
            for source in root.glob(rule[1:]):
                target = tmp_path / source.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)

    subprocess.run(["uv", "build", "--wheel"], cwd=tmp_path, check=True)
    with ZipFile(next((tmp_path / "dist").glob("*.whl"))) as wheel:
        files = set(wheel.namelist())
    for module in (root / "src/wardbook").glob("*.py"):
        assert f"wardbook/{module.name}" in files
    assert "wardbook/countries.csv" in files
    assert "wardbook/static/style.css" in files
    for template in (root / "src/wardbook/templates").glob("*.html"):
        assert f"wardbook/templates/{template.name}" in files
