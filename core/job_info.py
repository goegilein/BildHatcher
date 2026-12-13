"""Job info: written next to every export with the process blocks (file, J0 position and turn, settings of all
colours, X/Y/Z extent), the size of the scan area and an estimate of the processing time. Pure Python / numpy, no Qt.

Two files with the same content: <name>_info.txt for people and <name>_info.json for machines (internal machine
corrections). job_data builds the data, job_text renders the text from it. JSON: lengths in mm, angles in degrees,
times in seconds, machine coordinates; "format_version" is raised when the structure changes incompatibly.

Time estimate: every move at the speed the G-code gives it (burn and travel moves at the colour's speed, rapid moves
at the machine's rapid speed) plus the dwells (G4) of the machine commands of every process block. Not included:
acceleration and deceleration, the turn of the rotary axis between process blocks, the machine's own start-up.
"""
import datetime
import json
import re
from pathlib import Path

import numpy as np

from core.toolpath import MOVE_BURN, MOVE_RAPID

DWELL = re.compile(r"^\s*G4\b[^;]*?\b([SP])\s*([0-9.]+)", re.IGNORECASE)


def read_version():
    """BildHatcher version from version.json ("unknown" if it cannot be read)."""
    try:
        from PathManager import get_base_dir
        data = json.loads((get_base_dir() / "version.json").read_text(encoding="utf-8"))
        return f"{data['major']}.{data['minor']}.{data['patch']}"
    except Exception:
        return "unknown"


def dwell_seconds(lines):
    """Seconds of the G4 dwells in G-code lines (S: seconds, P: milliseconds)."""
    total = 0.0
    for line in lines:
        match = DWELL.match(line)
        if match:
            value = float(match.group(2))
            total += value if match.group(1).upper() == "S" else value / 1000
    return total


def format_time(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d} h"


class Stats:
    """Lengths (mm) and time (s) of moves."""
    def __init__(self):
        self.burn = self.travel = self.rapid = self.time = 0.0
        self.lines = 0

    def add(self, other, times=1):
        for key in ("burn", "travel", "rapid", "time"):
            setattr(self, key, getattr(self, key) + times * getattr(other, key))
        self.lines += times * other.lines


def layer_stats(layer, rapid_speed, start=None):
    """Stats of one layer, starting at `start` (xyz, or None: the travel to the first point is not counted).
    Returns (Stats, end point)."""
    stats = Stats()
    position = None if start is None else np.asarray(start, dtype=float)
    speed = layer.speed or 0
    for line in layer.polylines:
        line = np.asarray(line, dtype=float)
        if not len(line):
            continue
        stats.lines += 1
        points = line[:, :3]
        if position is not None:
            points = np.vstack([position, points])
            moves = line[:, 3]
        else:
            moves = line[1:, 3]
        lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
        burn = moves == MOVE_BURN
        rapid = moves == MOVE_RAPID
        travel = ~burn & ~rapid
        stats.burn += float(lengths[burn].sum())
        stats.rapid += float(lengths[rapid].sum())
        stats.travel += float(lengths[travel].sum())
        position = points[-1]
    if speed > 0:
        stats.time += (stats.burn + stats.travel) / speed
    if rapid_speed:
        stats.time += stats.rapid / rapid_speed
    return stats, position


def block_stats(block, rapid_speed):
    """{colour: Stats} and the total Stats of one process block (moves in the order of the G-code file)."""
    per_colour, total, position = {}, Stats(), None
    for layer in block.data or []:
        stats, position = layer_stats(layer, rapid_speed, position)
        per_colour.setdefault(tuple(layer.color), Stats()).add(stats)
        total.add(stats)
    return per_colour, total


def burn_points(block):
    """All end points of burn moves (and their start points): (N, 3), toolpath coordinates (without the offset)."""
    chunks = []
    for layer in block.data or []:
        for line in layer.polylines:
            line = np.asarray(line, dtype=float)
            if len(line) < 2:
                continue
            burn = np.flatnonzero(line[1:, 3] == MOVE_BURN) + 1
            if len(burn):
                chunks.append(line[np.unique(np.concatenate([burn, burn - 1])), :3])
    return np.vstack(chunks) if chunks else np.zeros((0, 3))


def _bounds(values):
    return [float(values.min()), float(values.max())]


def _range(bounds):
    low, high = bounds
    return f"{low:.2f} .. {high:.2f} mm ({high - low:.2f} mm)"


def _value(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _key(label):
    """'cylinder radius (mm)' -> 'cylinder_radius_mm'"""
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def _amounts(stats):
    return {"lines": stats.lines, "burn_mm": round(stats.burn, 3), "travel_mm": round(stats.travel + stats.rapid, 3),
            "time_s": round(stats.time, 3)}


def _block_file(files, number):
    """The .nc file of process block `number` among the exported file names (None: not a file of its own)."""
    pattern = re.compile(rf"_block-0*{number}\.nc$")
    return next((name for name in files if pattern.search(name)), None)


def block_data(number, block, machine_rapid_speed, dwell, files=(), settings_as=None):
    """Everything about one process block (one file) as plain data (JSON-ready). Lengths in mm, angles in degrees,
    times in seconds, machine coordinates (the offset included). settings_as: number of an earlier block with the
    same hatching (its hatch settings are not repeated in the text)."""
    settings = getattr(block, "settings", None) or {}
    per_colour, total = block_stats(block, machine_rapid_speed)
    hatch_of = {}
    for layer in block.data or []:
        if layer.polylines:
            entry = hatch_of.setdefault(tuple(layer.color), {"speed": layer.speed, "power": layer.power,
                                                              "hatch": layer.hatch})
            entry["hatch"] = entry["hatch"] or layer.hatch
    colour_entries = []
    for colour, stats in per_colour.items():
        r, g, b = (int(c) for c in colour)
        info = hatch_of.get(colour, {})
        h = info.get("hatch") or {}
        colour_entries.append({"rgb": [r, g, b], "hex": f"#{r:02X}{g:02X}{b:02X}", "pattern": h.get("pattern"),
                               "angle_deg": h.get("angle"), "line_distance_mm": h.get("distance_mm"),
                               "speed_mm_s": info.get("speed"), "power_percent": info.get("power"),
                               **_amounts(stats)})

    ref = [float(v) for v in block.ref_position]
    radius = float(getattr(block, "cylinder_radius", 0) or 0)
    points = burn_points(block)
    entry = {
        "number": number, "file": _block_file(files, number), "type": block.type,
        "post_processing": block.post_processing, "laser_mode": block.laser_mode,
        "power_mode": block.power_mode or None, "air_assist": block.air_assist,
        "enclosure_fan_percent": block.enclosure_fan,
        "ref_position": dict(zip("xyzr", ref)), "offset_mm": ref[:3], "turn_deg": ref[3],
        "cylinder_radius_mm": radius or None,
        "hatch_settings": {_key(k): v for k, v in settings.items() if v is not None},
        "hatch_settings_labels": {_key(k): k for k, v in settings.items() if v is not None},
        "hatch_settings_as_block": settings_as,
        "colours": colour_entries, "bounds_mm": None, "unrolled_arc_mm": None,
        "totals": {"lines": total.lines, "burn_mm": round(total.burn, 3),
                   "travel_mm": round(total.travel + total.rapid, 3), "dwell_s": round(dwell, 3),
                   "time_s": round(total.time + dwell, 3)},
    }
    if len(points):
        machine_points = points + np.asarray(ref[:3])
        entry["bounds_mm"] = {axis: _bounds(machine_points[:, i]) for i, axis in enumerate("xyz")}
        if radius:
            arc = radius * (np.arctan2(points[:, 0], points[:, 2] + radius) + np.radians(ref[3]))
            entry["unrolled_arc_mm"] = _bounds(arc)
    entry["_points"] = (machine_points if len(points) else None,
                        np.column_stack([arc, points[:, 1]]) if len(points) and radius else None)
    return entry


def block_lines(block):
    """Text lines of one process block (from block_data)."""
    title = f"Process block {block['number']}: {block['type']}"
    out = [title + (f"   ({block['file']})" if block["file"] else ""), "-" * 72]
    out.append(f"  Post processing:   {block['post_processing']}")
    out.append(f"  Laser mode:        {block['laser_mode']}")
    out.append(f"  Power mode:        {block['power_mode'] or '-'}")
    out.append(f"  Air assist:        {block['air_assist']}")
    out.append(f"  Enclosure fan:     {block['enclosure_fan_percent']} %")
    p = block["ref_position"]
    out.append(f"  J0 position:       X {p['x']:g} / Y {p['y']:g} / Z {p['z']:g} mm, turn {p['r']:.3f}°")
    if block["hatch_settings_as_block"]:
        out.append(f"  Hatch settings:    as process block {block['hatch_settings_as_block']}")
    elif block["hatch_settings"]:
        out.append("  Hatch settings:")
        for key, value in block["hatch_settings"].items():
            out.append(f"    {block['hatch_settings_labels'][key] + ':':<22}{_value(value)}")

    out.append(f"  Colours:           {len(block['colours'])}")
    for c in block["colours"]:
        r, g, b = c["rgb"]
        angle = "-" if c["angle_deg"] is None else f"{c['angle_deg']:g}°"
        distance = "-" if c["line_distance_mm"] is None else f"{c['line_distance_mm'] * 1000:.0f} µm"
        out.append(f"    RGB ({r:3d}, {g:3d}, {b:3d}) {c['hex']}")
        out.append(f"      pattern {c['pattern'] or '-'}, angle {angle}, line distance {distance}")
        out.append(f"      speed {_value(c['speed_mm_s'])} mm/s, power {_value(c['power_percent'])} %")
        out.append(f"      {c['lines']} lines, burn {c['burn_mm']:.0f} mm, travel {c['travel_mm']:.0f} mm, "
                   f"time {format_time(c['time_s'])}")

    bounds = block["bounds_mm"]
    if bounds:
        out.append("  Extent:           " + "".join(f"  {axis.upper()} {bounds[axis][0]:.2f} .. {bounds[axis][1]:.2f}"
                                                   for axis in "xyz") + " mm")
    else:
        out.append("  Extent:            (nothing to burn)")
    t = block["totals"]
    out.append(f"  Amount:            burn {t['burn_mm']:.0f} mm, travel {t['travel_mm']:.0f} mm, {t['lines']} lines")
    out.append(f"  Estimated time:    {format_time(t['time_s'])}"
               + (f" (incl. {format_time(t['dwell_s'])} dwell)" if t["dwell_s"] else ""))
    return out


NOTE = ("Time estimate: every move at the speed of the G-code plus the dwells (G4) of the machine commands. "
        "Not included: acceleration / deceleration, the turn of the rotary axis between process blocks, "
        "machine start-up.")


def _scan_area(entries):
    """Bounds of all burnt moves of the job (machine coordinates) and their unrolled extent on the cylinder."""
    points = [e["_points"][0] for e in entries if e["_points"][0] is not None]
    if not points:
        return None
    points = np.vstack(points)
    area = {axis: _bounds(points[:, i]) for i, axis in enumerate("xyz")}
    area["unrolled"] = None
    flat = [e["_points"][1] for e in entries if e["_points"][1] is not None]
    if flat:
        flat = np.vstack(flat)
        turns = [e["turn_deg"] for e in entries if e["cylinder_radius_mm"]]
        area["unrolled"] = {"width_mm": float(np.ptp(flat[:, 0])), "height_mm": float(np.ptp(flat[:, 1])),
                            "arc_mm": _bounds(flat[:, 0]), "turns_deg": [min(turns), max(turns)]}
    return area


def job_data(blocks, export_format, files=(), version=None, now=None):
    """The job info as plain data (written as JSON for machine corrections, rendered as text by job_text)."""
    now = now or datetime.datetime.now()
    machine = blocks[0].machine if blocks else None
    files = list(files)
    entries, first_of = [], {}
    for number, block in enumerate(blocks, start=1):
        m = block.machine or machine
        rapid = m.rapid_speed if m else 0
        dwell = 0.0
        if m:  # the mode commands written at the start of every process block
            for options, option in ((m.air_assist, block.air_assist), (m.power_modes, block.power_mode),
                                    (m.laser_modes, block.laser_mode)):
                dwell += dwell_seconds((options or {}).get(option, []))
        settings = getattr(block, "settings", None)
        settings_as = first_of.get(id(settings)) if settings else None
        if settings and settings_as is None:
            first_of[id(settings)] = number
        entries.append(block_data(number, block, rapid, dwell, files, settings_as))
    scan_area = _scan_area(entries)
    for entry in entries:
        del entry["_points"]

    def total(key):
        return round(sum(b["totals"][key] for b in entries), 3)
    return {
        "format_version": 2,
        "created": now.isoformat(timespec="seconds"),
        "bildhatcher_version": version or read_version(),
        "export_format": export_format,
        "machine_profile": machine.name if machine else None,
        "files": files,
        "units": {"length": "mm", "angle": "deg", "time": "s", "coordinates": "machine"},
        "process_blocks": entries,
        "scan_area": scan_area,
        "totals": {"process_blocks": len(entries),
                   "lines": sum(b["totals"]["lines"] for b in entries),
                   "burn_mm": total("burn_mm"), "travel_mm": total("travel_mm"),
                   "dwell_s": total("dwell_s"), "time_s": total("time_s")},
        "time_estimate_note": NOTE,
    }


def _scan_area_lines(area):
    out = ["Scan area (burnt moves, machine coordinates)", "=" * 72]
    if not area:
        return out + ["  (nothing to burn)"]
    out.append(f"  X {_range(area['x'])}")
    out.append(f"  Y {_range(area['y'])}")
    if area["z"][1] - area["z"][0] > 1e-9:
        out.append(f"  Z {_range(area['z'])}")
    u = area["unrolled"]
    if u:
        turns = u["turns_deg"]
        out.append(f"  Unrolled on the cylinder: {u['width_mm']:.2f} x {u['height_mm']:.2f} mm "
                   f"(arc from {u['arc_mm'][0]:.2f} to {u['arc_mm'][1]:.2f} mm), "
                   f"turns {turns[0]:.3f}° .. {turns[1]:.3f}°")
    return out


def job_text(data):
    """The job info text from job_data."""
    created = datetime.datetime.fromisoformat(data["created"])
    out = ["BildHatcher job info", "=" * 72,
           f"Created:           {created.strftime('%Y-%m-%d %H:%M:%S')}",
           f"BildHatcher:       {data['bildhatcher_version']}",
           f"Export format:     {data['export_format']}",
           f"Machine profile:   {data['machine_profile'] or '-'}"]
    if data["files"]:
        out.append("Files:")
        out += [f"  {name}" for name in data["files"]]
    out.append(f"Process blocks:    {len(data['process_blocks'])}")
    out.append("")
    for block in data["process_blocks"]:
        out += block_lines(block) + [""]
    out += _scan_area_lines(data["scan_area"]) + [""]
    t = data["totals"]
    out += ["Total", "=" * 72,
            f"  Process blocks:    {t['process_blocks']}",
            f"  Burn length:       {t['burn_mm']:.0f} mm",
            f"  Travel length:     {t['travel_mm']:.0f} mm",
            f"  Estimated time:    {format_time(t['time_s'])}",
            "",
            "Time estimate: every move at the speed of the G-code plus the dwells (G4) of the machine commands.",
            "Not included: acceleration / deceleration, the turn of the rotary axis between process blocks, "
            "machine start-up."]
    return "\n".join(out) + "\n"


def job_info(blocks, export_format, files=(), version=None, now=None):
    """The job info text for the exported process blocks."""
    return job_text(job_data(blocks, export_format, files, version, now))


def write_job_info(path, blocks, export_format, files=(), version=None):
    """Writes the job info as text (`path`, .txt) and as JSON next to it (same name, .json).
    Returns both paths."""
    data = job_data(blocks, export_format, files, version)
    json_path = str(Path(path).with_suffix(".json"))
    with open(path, "w", encoding="utf-8") as file:
        file.write(job_text(data))
    with open(json_path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False, default=_json_default)
    return path, json_path


def _json_default(value):
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)
