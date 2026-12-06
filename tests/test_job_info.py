"""Job info: the text file next to every export (settings of all colours, clusters, scan area, estimated time)."""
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
    assert "Clusters:          1" in text and "Scan area" in text and "Estimated time:" in text
    assert "incl. 0:00:01 h dwell" in text  # air assist on: G4 S1.0 per cluster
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
    c.gui.cyl_cluster_width_spinbox.setValue(20)
    run_hatching(c, pattern="FixedMeander", angle=90.0, hatch_mode="CylEquidistRad", cyl_rad=20.0)
    run_parser(c)
    _save(monkeypatch, tmp_path / "mug.jcode")
    c.parser.save_jcode()
    text = (tmp_path / "mug" / "mug_info.txt").read_text(encoding="utf-8")
    assert "Clusters:          3" in text and "Unrolled on the cylinder" in text
    assert "mug_block-1_cluster-3.nc" in text
    # all paths relative: the export folder can be moved as a whole
    jcode = (tmp_path / "mug" / "mug.jcode").read_text()
    assert [l for l in jcode.splitlines() if l.startswith("J1")] == \
        [f"J1 mug_block-1_cluster-{n}.nc" for n in (1, 2, 3)]
    assert str(tmp_path) not in jcode and str(tmp_path) not in text
    assert str(tmp_path) not in (tmp_path / "mug" / "mug_info.json").read_text(encoding="utf-8").replace("\\\\", "\\")
    assert "cylinder radius (mm): 20" in text and "cluster width (mm):   20" in text

    data = json.loads((tmp_path / "mug" / "mug_info.json").read_text(encoding="utf-8"))
    assert data["format_version"] == 1 and data["export_format"] == ".jcode"
    block = data["process_blocks"][0]
    assert block["hatch_settings"]["cylinder_radius_mm"] == 20
    clusters = block["clusters"]
    assert [c["file"] for c in clusters] == [f"mug_block-1_cluster-{n}.nc" for n in (1, 2, 3)]
    for cluster in clusters:
        assert set(cluster["bounds_mm"]) == {"x", "y", "z"}
        low, high = cluster["bounds_mm"]["z"]
        assert low <= high
        assert set(cluster["ref_position"]) == {"x", "y", "z", "r"}
        assert cluster["ref_position"]["r"] == cluster["turn_deg"]
    assert data["totals"]["clusters"] == 3 and data["totals"]["time_s"] > 0
    # the text shows the Z extent of every cluster
    assert sum(" Z " in line for line in text.splitlines() if ": turn " in line) == 3


def test_info_file_with_the_txt_export(job, tmp_path, monkeypatch):
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))
    job.parser.save_txt()
    assert "Export format:     .txt" in (tmp_path / "temp_info.txt").read_text(encoding="utf-8")
    data = json.loads((tmp_path / "temp_info.json").read_text(encoding="utf-8"))
    assert data["export_format"] == ".txt" and data["process_blocks"][0]["clusters"][0]["file"] is None
