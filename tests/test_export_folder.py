"""Export (.jcode / .gcode): always into a new folder named like the file (without extension)."""
import pytest
from PyQt6 import QtWidgets

from test_characterization import load_image, make_test_image, run_hatching, run_parser


@pytest.fixture
def job(app_components):
    c = app_components
    load_image(c, make_test_image())
    run_hatching(c, pattern="FixedMeander", angle=0.0)
    run_parser(c)
    return c


def _answer_save(monkeypatch, path):
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))


def test_jcode_export_goes_into_its_own_folder(job, tmp_path, monkeypatch):
    _answer_save(monkeypatch, tmp_path / "job.jcode")
    job.parser.save_jcode()
    folder = tmp_path / "job"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["job"]  # nothing next to the folder
    assert (folder / "job.jcode").is_file()
    blocks = sorted(folder.glob("job_block-*.nc"))
    assert [p.name for p in blocks] == ["job_block-01.nc"]
    assert f"\nJ1 {blocks[0].name}" in (folder / "job.jcode").read_text()  # relative: next to the J-code


def test_gcode_export_goes_into_its_own_folder(job, tmp_path, monkeypatch):
    _answer_save(monkeypatch, tmp_path / "part")  # without extension
    job.parser.save_gcode()
    assert (tmp_path / "part" / "part.gcode").is_file()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["part"]


def test_cancel_and_existing_folder(job, tmp_path, monkeypatch):
    _answer_save(monkeypatch, "")
    job.parser.save_jcode()
    assert not any(tmp_path.iterdir())

    folder = tmp_path / "job"
    folder.mkdir()
    (folder / "old.txt").write_text("x")
    _answer_save(monkeypatch, tmp_path / "job.gcode")
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.StandardButton.No)
    job.parser.save_gcode()
    assert not (folder / "job.gcode").exists()  # declined: nothing written
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes)
    job.parser.save_gcode()
    assert (folder / "job.gcode").is_file() and (folder / "old.txt").is_file()
