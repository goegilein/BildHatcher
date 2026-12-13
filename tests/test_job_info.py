"""Job info: the text file next to every export (process blocks, settings of all colours, scan area, estimated time)."""
import dataclasses
import json

import numpy as np
import pytest
from PyQt6 import QtWidgets

from core import job_info
from core.toolpath import Layer, MOVE_BURN, MOVE_RAPID, MOVE_TRAVEL
from test_characterization import load_image, make_test_image, run_hatching, run_parser


def test_time_of_known_moves():
    layer = Layer((0, 0, 0), [np.array([[0, 0, 0, MOVE_TRAVEL], [10, 0, 0, MOVE_BURN]]),        # burn 10
                              np.array([[10, 5, 0, MOVE_TRAVEL], [0, 5, 0, MOVE_BURN],          # travel 5, burn 10
                                        [-6, 5, 0, MOVE_RAPID]])], speed=5.0)                 # rapid 6
    stats, end = job_info.layer_stats(layer, rapid_speed=3.0)
    assert (stats.burn, stats.travel, stats.rapid, stats.lines) == (20, 5, 6, 2)
    assert stats.time == pytest.approx(25 / 5 + 6 / 3)
    assert list(end) == [-6, 5, 0]


def test_dwells_and_time_format():
    assert job_info.dwell_seconds(["M8", "G4 S1.0 ; wait", "G4 P500", "G1 X1"]) == pytest.approx(1.5)
    assert job_info.format_time(3725) == "1:02:05 h"


@pytest.fixture
def job(app_components):
    c = app_components
    load_image(c, make_test_image())
    run_hatching(c, pattern="FixedMeander", angle=30.0)
    run_parser(c, power_format="max", speed_format="max", max_power=70, max_speed=40, air_assist="on")
    return c


def _save(monkeypatch, path):
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))


def test_info_file_with_the_gcode_export(job, tmp_path, monkeypatch):
    _save(monkeypatch, tmp_path / "part.gcode")
    job.parser.save_gcode()
    text = (tmp_path / "part" / "part_info.txt").read_text(encoding="utf-8")
    assert "Export format:     .gcode" in text and "part.gcode" in text
    assert "pattern FixedMeander, angle 30°, line distance" in text
    assert "speed 40 mm/s, power 70 %" in text
    assert "Process blocks:    1" in text and "Scan area" in text and "Estimated time:" in text
    assert "incl. 0:00:01 h dwell" in text  # air assist on: G4 S1.0 per process block
    data = json.loads((tmp_path / "part" / "part_info.json").read_text(encoding="utf-8"))
    colour = data["process_blocks"][0]["colours"][0]
    assert colour["pattern"] == "FixedMeander" and colour["angle_deg"] == 30
    assert colour["speed_mm_s"] == 40 and colour["power_percent"] == 70
    assert data["process_blocks"][0]["totals"]["dwell_s"] == pytest.approx(1.0)


def test_info_file_with_the_jcode_export_on_a_cylinder(app_components, tmp_path, monkeypatch):
    c = app_components
    dh = c.data_handler
    dh.machine_profile = dataclasses.replace(dh.machine_profile, cylinder_laser_distance=17)
    load_image(c, make_test_image(width_px=600, height_px=80))
    c.gui.cyl_block_width_spinbox.setValue(20)
    run_hatching(c, pattern="FixedMeander", angle=90.0, hatch_mode="CylEquidistRad", cyl_rad=20.0)
    run_parser(c)
    _save(monkeypatch, tmp_path / "mug.jcode")
    c.parser.save_jcode()
    text = (tmp_path / "mug" / "mug_info.txt").read_text(encoding="utf-8")
    names = [f"mug_block-{n:02d}.nc" for n in (1, 2, 3)]
    assert "Process blocks:    3" in text and "Unrolled on the cylinder" in text
    assert all(name in text for name in names)
    # all paths relative: the export folder can be moved as a whole
    jcode = (tmp_path / "mug" / "mug.jcode").read_text()
    assert [l for l in jcode.splitlines() if l.startswith("J1")] == [f"J1 {name}" for name in names]
    assert str(tmp_path) not in jcode and str(tmp_path) not in text
    assert str(tmp_path) not in (tmp_path / "mug" / "mug_info.json").read_text(encoding="utf-8").replace("\\\\", "\\")
    assert "cylinder radius (mm): 20" in text and "block width (mm):     20" in text
    # the hatch settings once, the other blocks of the same hatching refer to them
    assert text.count("cylinder radius (mm): 20") == 1 and text.count("Hatch settings:    as process block 1") == 2

    data = json.loads((tmp_path / "mug" / "mug_info.json").read_text(encoding="utf-8"))
    assert data["format_version"] == 2 and data["export_format"] == ".jcode"
    blocks = data["process_blocks"]
    assert [b["file"] for b in blocks] == names
    assert blocks[0]["hatch_settings"]["cylinder_radius_mm"] == 20
    for block in blocks:
        assert set(block["bounds_mm"]) == {"x", "y", "z"}
        low, high = block["bounds_mm"]["z"]
        assert low <= high
        assert set(block["ref_position"]) == {"x", "y", "z", "r"}
        assert block["ref_position"]["r"] == block["turn_deg"]
    assert data["scan_area"]["unrolled"]["width_mm"] > 0
    assert data["totals"]["process_blocks"] == 3 and data["totals"]["time_s"] > 0
    # the text shows the Z extent of every process block
    assert sum(" Z " in line for line in text.splitlines() if line.startswith("  Extent:")) == 3


def test_offset_is_the_j0_position(app_components, tmp_path, monkeypatch):
    """The offset is not added to the toolpath of the .nc files: it is the J0 position of every block; the G-code
    export (no J0) adds it to the coordinates."""
    c = app_components
    load_image(c, make_test_image())
    run_hatching(c, pattern="FixedMeander", angle=0.0)
    run_parser(c)
    plain = c.parser.all_process_blocks()[0]
    run_parser(c, offset=(1.5, -2.0, 0.25))
    block = c.parser.all_process_blocks()[0]
    assert block.ref_position == [1.5, -2.0, 0.25, 0.0]
    assert all(np.array_equal(a, b) for la, lb in zip(plain.data, block.data)
               for a, b in zip(la.polylines, lb.polylines))
    _save(monkeypatch, tmp_path / "job.jcode")
    c.parser.save_jcode()
    assert "J0 X1.5 Y-2 Z0.25 R0" in (tmp_path / "job" / "job.jcode").read_text()
    data = json.loads((tmp_path / "job" / "job_info.json").read_text(encoding="utf-8"))
    low_x = data["process_blocks"][0]["bounds_mm"]["x"][0]
    assert low_x == pytest.approx(job_info.burn_points(block)[:, 0].min() + 1.5)
    _save(monkeypatch, tmp_path / "flat.gcode")
    c.parser.save_gcode()
    from core import gcode
    body = "\n".join(gcode.generate_gcode(block, with_offset=True))
    assert body in (tmp_path / "flat" / "flat.gcode").read_text()
    assert body != "\n".join(gcode.generate_gcode(block)).replace("(J0 position)", "(included in the coordinates)")


def test_info_file_with_the_txt_export(job, tmp_path, monkeypatch):
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))
    job.parser.save_txt()
    assert "Export format:     .txt" in (tmp_path / "temp_info.txt").read_text(encoding="utf-8")
    data = json.loads((tmp_path / "temp_info.json").read_text(encoding="utf-8"))
    assert data["export_format"] == ".txt" and data["process_blocks"][0]["file"] is None
