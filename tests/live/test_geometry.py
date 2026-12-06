"""Live test for the ``geom_*`` COMSOL geometry tools.

Runs against a private COMSOL 6.4 server started by :class:`tests.live.harness.LiveSession`
(COMSOL servers accept only one client, so the harness isolates every test run).

The actual MCP tool functions are exercised end-to-end: a minimal fake ``App``
wires the tool module to the live ``mph.Model`` while ``run_tool`` executes on
the calling thread, so every assertion checks real Java/COMSOL behaviour.

Run with::

    python tests/live/test_geometry.py
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "live"))

# Keep artifacts of this test out of the repository.
_WORKDIR = tempfile.mkdtemp(prefix="comsol_geom_live_")
os.environ["COMSOL_MCP_WORKDIR"] = _WORKDIR
os.environ.setdefault("COMSOL_TEST_CORES", "2")

from harness import LiveSession  # noqa: E402
from comsol_mcp.tools import common, geometry_tools  # noqa: E402

FAILURES: list[tuple[str, str]] = []
_CHECKS: list[str] = []
_MODEL_COUNTER = [0]


# ---------------------------------------------------------------------------
# Assertion helpers
# ---------------------------------------------------------------------------

def check(condition, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def approx(actual, expected, tol, message: str = "") -> None:
    check(actual is not None, f"{message}: value is None (expected {expected})")
    delta = abs(float(actual) - float(expected))
    check(delta <= tol, f"{message}: {actual} != {expected} (delta {delta:.3e} > {tol:.3e})")


def near(actual, expected, rel=1e-6, message: str = "") -> None:
    check(actual is not None, f"{message}: value is None (expected {expected})")
    delta = abs(float(actual) - float(expected))
    check(delta <= rel * max(abs(float(expected)), 1e-12),
          f"{message}: {actual} != {expected} (rel delta {delta / max(abs(expected), 1e-12):.3e})")


class Harness:
    """Collects the fake App / tool registry bound to the live COMSOL session."""

    class DummyServer:
        def __init__(self) -> None:
            self.tools: dict[str, object] = {}

        def add_tool(self, fn, *, name=None, description=None, title=None,
                     structured_output=False) -> None:
            self.tools[name or fn.__name__] = fn

    class Models:
        def __init__(self) -> None:
            self.current = None

        def get(self, ref=None):
            if ref is not None:
                raise KeyError(f"this live test only uses the current model, got {ref!r}")
            return self.current

        def list(self):
            return [{"name": self.current.name()}] if self.current is not None else []

        def current_name(self):
            return self.current.name() if self.current is not None else None

    class Executor:
        def call(self, fn):
            return fn()

    def __init__(self) -> None:
        self.server = self.DummyServer()
        self.models = self.Models()
        self.executor = self.Executor()
        self.app = SimpleNamespace(
            models=self.models,
            executor=self.executor,
            jobs=None,
            settings=SimpleNamespace(
                artifact_root=str(Path(_WORKDIR) / "artifacts"),
                max_output_items=400,
            ),
        )

    def install(self) -> None:
        geometry_tools.register(self.server, self.app)
        common.APP = self.app

    def __call__(self, name: str, **kwargs):
        tool = self.server.tools.get(name)
        check(tool is not None, f"tool {name!r} is not registered")
        raw = tool(**kwargs)
        check(isinstance(raw, str), f"tool {name!r} did not return a JSON string")
        payload = json.loads(raw)
        check(payload.get("ok") is True,
              f"tool {name!r} failed: {payload.get('error')} / hint={payload.get('hint')}")
        return payload

    def fails(self, name: str, **kwargs):
        tool = self.server.tools.get(name)
        check(tool is not None, f"tool {name!r} is not registered")
        payload = json.loads(tool(**kwargs))
        check(payload.get("ok") is False, f"tool {name!r} unexpectedly succeeded: {payload}")
        check(bool(payload.get("error")), f"tool {name!r} failure has no error message")
        return payload

    def new_model(self, live, tag: str, dimension: int = 3):
        """Create an isolated model with comp1/geom1 and make it current."""
        _MODEL_COUNTER[0] += 1
        name = f"test_{tag}_{_MODEL_COUNTER[0]}"
        model = live.client.create(name)
        comp = model.java.component().create("comp1", True)
        comp.geom().create("geom1", int(dimension))
        self.models.current = model
        return model


def run_test(name: str):
    def decorator(fn):
        t0 = time.time()
        try:
            fn()
            print(f"  [ok]   {name}  ({time.time() - t0:.1f}s)")
            _CHECKS.append(name)
        except Exception:
            print(f"  [FAIL] {name}")
            FAILURES.append((name, traceback.format_exc()))
        return fn
    return decorator


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def tests(H: Harness, live) -> None:
    artifacts = Path(_WORKDIR) / "artifacts"

    @run_test("geom_list / geom_create / duplicate error")
    def _():
        H.models.current = live.model
        data = H("geom_list")
        check(data["count"] >= 1, "expected at least one geometry")
        first = data["geometries"][0]
        check(first["geometry"] == "geom1" and first["sdim"] == 3,
              f"unexpected geometry entry: {first}")
        created = H("geom_create", geometry="geom_2d", dimension=2)
        check(created["geometry"] == "geom_2d" and created["dimension"] == 2, created)
        listing = H("geom_list")
        check(listing["count"] == 2, f"expected 2 geometries, got {listing['count']}")
        err = H.fails("geom_create", geometry="geom1")
        check(err["code"] == "geometry_exists", f"unexpected error code: {err}")

    @run_test("geom_primitive block + stats + bbox + measure")
    def _():
        H.models.current = live.model
        data = H("geom_primitive", kind="block", size=["0.1", "0.05", "0.02"])
        check(data["tag"] == "blk1", f"expected blk1, got {data['tag']}")
        check(data["built"] is True, "block was not built")
        counts = data["counts"]
        check(counts["n_domains"] == 1 and counts["n_boundaries"] == 6,
              f"unexpected counts: {counts}")
        check(counts["n_edges"] == 12 and counts["n_vertices"] == 8, f"counts: {counts}")
        approx(data["bbox"]["xmax"], 0.1, 1e-9, "bbox xmax")
        approx(data["bbox"]["ymax"], 0.05, 1e-9, "bbox ymax")
        approx(data["bbox"]["zmax"], 0.02, 1e-9, "bbox zmax")
        stats = H("geom_stats")
        check(stats["settings"]["sdim"] == 3, stats["settings"])
        check(stats["objects"][0]["name"] == "blk1", stats["objects"])
        vol = H("geom_measure", entity_dim=3)
        approx(vol["volume"], 1e-4, 1e-12, "block volume")
        check(vol["measure_kind"] == "volume", vol)
        area = H("geom_measure", entity_dim=2)
        approx(area["area"], 0.016, 1e-9, "block boundary area")
        bbox = H("geom_bbox")
        approx(bbox["xmin"], 0.0, 1e-12, "bbox xmin")
        check(bbox["all_objects"] == ["blk1"], bbox["all_objects"])
        per_object = H("geom_bbox", objects=["blk1"])
        approx(per_object["objects"][0]["bbox"]["xmax"], 0.1, 1e-9, "object bbox xmax")
        valid = H("geom_validate")
        check(valid["valid"] is True and valid["problems"] == [], valid)

    @run_test("geom_entity_info (domains/boundaries/edges + bbox filter)")
    def _():
        H.models.current = live.model
        boundaries = H("geom_entity_info", entity_dim=2)
        check(boundaries["total"] == 6 and boundaries["returned"] == 6, boundaries)
        check(all("bbox" in item and "area" in item for item in boundaries["entities"]),
              "boundary entries must carry bbox + area")
        top = H("geom_entity_info", entity_dim=2,
                filter_bbox=[None, None, None, None, 0.0199, 0.0201])
        check(top["returned"] == 1, f"expected 1 top boundary, got {top['returned']}")
        top_item = top["entities"][0]
        check(top_item["id"] == 4, f"top boundary should be #4, got {top_item['id']}")
        approx(top_item["area"], 0.005, 1e-9, "top boundary area")
        approx(top_item["bbox"]["zmax"], 0.02, 1e-9, "top boundary zmax")
        domains = H("geom_entity_info", entity_dim=3)
        check(domains["total"] == 1, domains)
        approx(domains["entities"][0]["volume"], 1e-4, 1e-12, "domain volume")
        edges = H("geom_entity_info", entity_dim=1)
        check(edges["total"] == 12, edges)
        total_length = sum(item["length"] for item in edges["entities"])
        approx(total_length, 0.68, 1e-9, "sum of edge lengths")
        check(all("vertices" in item for item in edges["entities"]), "edges need vertex pairs")
        points = H("geom_entity_info", entity_dim=0)
        check(points["total"] == 8 and len(points["entities"][0]["center"]) == 3, points)
        limited = H("geom_entity_info", entity_dim=1, limit=5)
        check(limited["returned"] == 5 and limited["truncated"] is True, limited)

    @run_test("geom_primitive cylinder (build=False) + geom_boolean Difference")
    def _():
        H.models.current = live.model
        cyl = H("geom_primitive", kind="cylinder", r="0.005", h="0.04",
                pos=["0.05", "0.025", "-0.01"], build=False)
        check(cyl["tag"] == "cyl1" and cyl["built"] is False, cyl)
        diff = H("geom_boolean", operation="Difference", input=["blk1"], subtract=["cyl1"])
        check(diff["tag"] == "dif1" and diff["type"] == "Difference", diff)
        counts = diff["counts"]
        check(counts["n_domains"] == 1, f"expected 1 domain, got {counts}")
        check(counts["n_boundaries"] == 10, f"expected 10 boundaries, got {counts}")
        expected = 0.1 * 0.05 * 0.02 - math.pi * 0.005 ** 2 * 0.02
        volume = H("geom_measure", entity_dim=3)["volume"]
        check(abs(volume - expected) < 1e-6,
              f"block-with-hole volume {volume} differs from {expected}")
        err = H.fails("geom_boolean", operation="Frobnicate", input=["blk1"])
        check("Union" in (err.get("hint") or ""), f"error must suggest operations: {err}")

    @run_test("geom_boolean Union with merged interior boundary")
    def _():
        H.new_model(live, "union")
        H("geom_primitive", kind="block", size=["0.1", "0.05", "0.02"])
        H("geom_primitive", kind="block", size=["0.1", "0.05", "0.02"],
          pos=["0.1", "0", "0"], build=False)
        union = H("geom_boolean", operation="Union", input=["blk1", "blk2"], intbnd=False)
        check(union["counts"]["n_domains"] == 1, union["counts"])
        volume = H("geom_measure", entity_dim=3)["volume"]
        approx(volume, 2e-4, 1e-9, "union volume")
        # Two 6-face blocks sharing one face: the shared face pair disappears,
        # the 10 remaining outer faces stay separate in the B-rep.
        check(union["counts"]["n_boundaries"] == 10, union["counts"])

    @run_test("2D fillet on rectangle")
    def _():
        H.new_model(live, "fillet2d", dimension=2)
        rect = H("geom_primitive", kind="rectangle", size=["1", "0.5"])
        check(rect["counts"]["n_boundaries"] == 4, rect["counts"])
        fillet = H("geom_fillet", entities={"r1": [1, 2, 3, 4]}, radius=0.1)
        check(fillet["type"] == "Fillet", fillet)
        check(fillet["counts"]["n_boundaries"] == 8, fillet["counts"])
        expected = 0.5 - 4 * (0.1 * 0.1 - math.pi * 0.1 ** 2 / 4)
        area = H("geom_measure", entity_dim=2)["area"]
        # COMSOL's CAD kernel represents arcs with a fine polygon approximation.
        approx(area, expected, 1e-5, "2D fillet area")

    @run_test("2D chamfer on rectangle")
    def _():
        H.new_model(live, "chamfer2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["1", "0.5"])
        chamfer = H("geom_chamfer", entities={"r1": [1, 2, 3, 4]}, distance=0.1)
        check(chamfer["type"] == "Chamfer", chamfer)
        expected = 0.5 - 4 * (0.5 * 0.1 * 0.1)
        area = H("geom_measure", entity_dim=2)["area"]
        approx(area, expected, 1e-6, "2D chamfer area")

    @run_test("geom_workplane + geom_extrude (volume)")
    def _():
        H.new_model(live, "extrude")
        plane = H("geom_workplane", quickplane="xy",
                  features=[{"type": "Rectangle", "size": ["1", "0.5"]}])
        check(plane["tag"] == "wp1" and plane["inner_features"][0]["type"] == "Rectangle", plane)
        check(plane["built"] is True, plane)
        ext = H("geom_extrude", distance="0.2")
        check(ext["type"] == "Extrude" and ext["counts"]["n_domains"] == 1, ext)
        volume = H("geom_measure", entity_dim=3)["volume"]
        approx(volume, 0.1, 1e-8, "extruded volume")

    @run_test("geom_revolve (full revolution volume)")
    def _():
        H.new_model(live, "revolve")
        H("geom_workplane", quickplane="xy",
          features=[{"type": "Rectangle", "size": ["0.1", "0.2"], "pos": ["0.5", "0"]}])
        rev = H("geom_revolve", angle=360, pos=["0", "0"], axis=["0", "1"])
        check(rev["type"] == "Revolve" and rev["counts"]["n_domains"] == 1, rev)
        volume = H("geom_measure", entity_dim=3)["volume"]
        expected = math.pi * (0.6 ** 2 - 0.5 ** 2) * 0.2
        near(volume, expected, rel=1e-2, message="revolved volume")

    @run_test("geom_transform Move / Rotate / Scale / Mirror")
    def _():
        H.new_model(live, "move2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["1", "1"])
        moved = H("geom_transform", operation="Move", objects=["r1"],
                  displ=["2", "3"])
        check(moved["type"] == "Move", moved)
        approx(moved["bbox"]["xmin"], 2.0, 1e-9, "moved xmin")
        approx(moved["bbox"]["ymax"], 4.0, 1e-9, "moved ymax")

        H.new_model(live, "rotate2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["2", "1"])
        rotated = H("geom_transform", operation="Rotate", objects=["r1"], rot=90,
                    pos=["0", "0"], axis=["0", "0", "1"])
        check(rotated["type"] == "Rotate", rotated)
        approx(rotated["bbox"]["xmin"], -1.0, 1e-6, "rotated xmin")
        approx(rotated["bbox"]["xmax"], 0.0, 1e-6, "rotated xmax")
        approx(rotated["bbox"]["ymax"], 2.0, 1e-6, "rotated ymax")

        H.new_model(live, "scale2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["1", "1"])
        scaled = H("geom_transform", operation="Scale", objects=["r1"], factor=2,
                   pos=["0", "0"])
        check(scaled["type"] == "Scale", scaled)
        approx(scaled["bbox"]["xmax"], 2.0, 1e-9, "scaled xmax")
        approx(scaled["bbox"]["ymax"], 2.0, 1e-9, "scaled ymax")

        H.new_model(live, "mirror2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["1", "1"], pos=["1", "0"])
        mirrored = H("geom_transform", operation="Mirror", objects=["r1"],
                     pos=["0", "0"], axis=["1", "0"])
        check(mirrored["type"] == "Mirror", mirrored)
        approx(mirrored["bbox"]["xmin"], -2.0, 1e-6, "mirrored xmin")
        approx(mirrored["bbox"]["xmax"], -1.0, 1e-6, "mirrored xmax")

    @run_test("geom_transform Array / Copy / RigidTransform")
    def _():
        H.new_model(live, "array2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["1", "1"])
        array = H("geom_transform", operation="Array", objects=["r1"], size=2,
                  displ=["1", "0"])
        check(array["type"] == "Array", array)
        check(array["counts"]["n_domains"] >= 2, array["counts"])
        approx(array["bbox"]["xmax"], 2.0, 1e-6, "array bbox xmax")

        H.new_model(live, "copy2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["1", "1"])
        copied = H("geom_transform", operation="Copy", objects=["r1"], displ=["2", "0"])
        check(copied["type"] == "Copy", copied)
        approx(copied["bbox"]["xmax"], 3.0, 1e-6, "copy bbox xmax")

        H.new_model(live, "rigid3d", dimension=3)
        H("geom_primitive", kind="block", size=["1", "1", "1"])
        rigid = H("geom_transform", operation="RigidTransform", objects=["blk1"],
                  displ=["1", "1", "1"], rot=90, axis=["0", "0", "1"])
        check(rigid["type"] == "RigidTransform", rigid)
        check(rigid["bbox"] is not None, "rigid transform bbox missing")
        approx(rigid["bbox"]["zmax"], 2.0, 1e-6, "rigid transform zmax")

    @run_test("geom_sweep / geom_loft / geom_midsurface creation")
    def _():
        H.new_model(live, "sweep", dimension=3)
        H("geom_primitive", kind="block", size=["0.1", "0.1", "0.01"])
        swept = H("geom_sweep", entities={"blk1": [4]}, entity_dim=2,
                  spine={"blk1": [1]}, build=False)
        check(swept["type"] == "Sweep", swept)
        check("swe1" in H("geom_stats")["features"], "Sweep feature missing")

        H.new_model(live, "loft", dimension=3)
        H("geom_primitive", kind="block", size=["0.1", "0.1", "0.01"])
        loft = H("geom_loft", build=False)
        check(loft["type"] == "Loft" and "loft1" in H("geom_stats")["features"], loft)

        H.new_model(live, "midsurf", dimension=3)
        H("geom_primitive", kind="block", size=["0.1", "0.05", "0.002"])
        mid = H("geom_midsurface", build=False)
        check(mid["type"] == "Midsurface" and "mid1" in H("geom_stats")["features"], mid)

    @run_test("geom_thicken (3D surface -> solid shell)")
    def _():
        H.new_model(live, "thicken", dimension=3)
        # COMSOL 3D Thicken requires SURFACE input objects.
        H("geom_primitive", kind="block", size=["0.1", "0.05", "0.02"],
          properties={"type": "surface"})
        thick = H("geom_thicken", objects=["blk1"], thickness=0.002)
        check(thick["type"] == "Thicken", thick)
        volume = H("geom_measure", entity_dim=3)["volume"]
        check(volume > 0, f"thickened shell volume should be positive, got {volume}")
        check(volume < 1e-4, f"thickened shell should be thinner than the block: {volume}")
        # 2D variant: thicken rectangle boundaries into a frame
        H.new_model(live, "thicken2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["1", "0.5"])
        frame = H("geom_thicken", entities={"r1": [1, 2, 3, 4]}, thickness=0.1)
        check(frame["type"] == "Thicken2D", frame)
        area = H("geom_measure", entity_dim=2)["area"]
        check(0.2 < area < 0.5, f"2D thickened frame area unexpected: {area}")

    @run_test("geom_export STL + geom_import round-trip")
    def _():
        H.new_model(live, "export", dimension=3)
        H("geom_primitive", kind="block", size=["0.1", "0.05", "0.02"])
        stl_path = artifacts / "block_test.stl"
        exported = H("geom_export", export_type="stl", path=str(stl_path))
        check(exported["format"] == "stlbin", exported)
        check(exported["exists"] is True and exported["size"] > 100, exported)
        check(Path(exported["path"]).exists(), "exported STL missing on disk")
        auto = H("geom_export", export_type="step")
        check(auto["exists"] is True and auto["size"] > 100, auto)
        check(Path(auto["path"]).exists(), "auto-path STEP export missing")

        H.new_model(live, "import", dimension=3)
        imported = H("geom_import", filename=str(stl_path))
        check(imported["counts"]["n_domains"] == 1, imported["counts"])
        check(imported["counts"]["n_boundaries"] == 6, imported["counts"])
        err = H.fails("geom_export", export_type="vtk")
        check("not supported" in (err.get("hint") or "").lower(), err)

    @run_test("geom_selection_actions BoxSelection -> global entity numbers")
    def _():
        # Self-contained block-with-hole geometry so the entity numbering is known:
        # top face of the difference result is boundary 4, area = 0.1*0.05 - pi*r^2.
        H.new_model(live, "seldiff", dimension=3)
        H("geom_primitive", kind="block", size=["0.1", "0.05", "0.02"])
        H("geom_primitive", kind="cylinder", r="0.005", h="0.04",
          pos=["0.05", "0.025", "-0.01"], build=False)
        H("geom_boolean", operation="Difference", input=["blk1"], subtract=["cyl1"])
        sel = H("geom_selection_actions", selection_type="BoxSelection",
                entity_dim=2, zmin="0.0199", zmax="0.0201", condition="inside")
        check(sel["tag"] == "boxsel1", sel)
        check(sel["matched"] == [4], f"expected top face [4], got {sel['matched']}")
        check(sel["source"] == "geom1_boxsel1", sel["source"])
        measured = H("geom_measure", entity_dim=2, entities=sel["matched"])
        expected_top = 0.1 * 0.05 - math.pi * 0.005 ** 2
        # The CAD kernel's circular hole is polygonal at the 1e-7 level.
        approx(measured["area"], expected_top, 1e-6, "selected top face area")

        # Multi-object geometry: global numbering must include both blocks.
        H.new_model(live, "selmap", dimension=3)
        H("geom_primitive", kind="block", size=["0.1", "0.1", "0.1"])
        H("geom_primitive", kind="block", size=["0.1", "0.1", "0.1"],
          pos=["0.2", "0", "0"], build=False)
        H("geom_build")
        top = H("geom_selection_actions", selection_type="BoxSelection", entity_dim=2,
                zmin="0.0999", zmax="0.1001", condition="inside")
        check(top["matched"] == [4, 10],
              f"expected global top faces [4, 10], got {top['matched']}")
        info = H("geom_entity_info", entity_dim=2,
                 filter_bbox=[None, None, None, None, 0.0999, 0.1001])
        check(info["returned"] == 2, info)
        check(sorted(item["id"] for item in info["entities"]) == [4, 10], info)

        explicit = H("geom_selection_actions", selection_type="ExplicitSelection",
                     entity_dim=2, entities={"blk1": [4]})
        check(explicit["matched"] == [4], explicit)
        err = H.fails("geom_selection_actions", selection_type="FrobnicateSelection")
        check("selection" in (err.get("hint") or "").lower(), err)

    @run_test("geom_feature editing: get/set properties, rename, reorder, delete")
    def _():
        H.new_model(live, "edit", dimension=3)
        H("geom_primitive", kind="block", size=["0.1", "0.1", "0.1"])
        props = H("geom_get_properties", tag="blk1")
        check("size" in props["properties"], props["properties"].keys())
        check(props["properties"]["size"]["type"] in ("DoubleArray", "string",
              "DoubleArray "), f"unexpected size type: {props['properties']['size']}")
        changed = H("geom_set_properties", tag="blk1",
                    properties={"size": ["0.2", "0.1", "0.05"]}, build=True)
        approx(changed["bbox"]["xmax"], 0.2, 1e-9, "resized block xmax")
        renamed = H("geom_rename_feature", tag="blk1", label="Base Block")
        check(renamed["label"] == "Base Block", renamed)
        renamed_tag = H("geom_rename_feature", tag="blk1", new_tag="base")
        check("base" in renamed_tag["features"], renamed_tag)
        H("geom_primitive", kind="cylinder", r="0.01", h="0.1", build=False)
        reorder = H("geom_reorder_feature", tag="cyl1", index=0)
        check(reorder["features"][0] == "cyl1", reorder)
        deleted = H("geom_delete_feature", tag="cyl1")
        check("cyl1" not in deleted["features"], deleted)
        props_err = H.fails("geom_get_properties", tag="nope")
        check("not found" in (props_err.get("error") or "").lower(), props_err)

    @run_test("geom_add generic + invalid type suggestions")
    def _():
        H.new_model(live, "add", dimension=3)
        added = H("geom_add", feature_type="Sphere",
                  properties={"r": "0.01", "pos": ["0", "0", "0"]})
        check(added["type"] == "Sphere" and added["tag"] == "sph1", added)
        check(added["counts"]["n_domains"] == 1, added["counts"])
        err = H.fails("geom_add", feature_type="Blocc")
        check("Did you mean" in (err.get("hint") or ""), err)
        check("Block" in (err.get("hint") or ""), err)

    @run_test("geom_build / geom_run_feature incremental building")
    def _():
        H.new_model(live, "build", dimension=3)
        block = H("geom_primitive", kind="block", size=["0.1", "0.1", "0.1"],
                  build=False)
        check(block["built"] is False, block)
        built = H("geom_build")
        check(built["counts"]["n_domains"] == 1, built["counts"])
        H("geom_primitive", kind="sphere", r="0.01", pos=["0.2", "0", "0"],
          build=False)
        partial = H("geom_run_feature", tag="sph1")
        check(partial["built"] is True, partial)
        check(partial["feature"]["tag"] == "sph1", partial["feature"])
        check(len(partial["features"]) == 2, partial["features"])
        full = H("geom_build")
        check(full["counts"]["n_domains"] == 2, full["counts"])
        approx(full["bbox"]["xmax"], 0.21, 1e-9, "bbox after sphere")

    @run_test("geom_primitive sphere/cone/torus builds")
    def _():
        H.new_model(live, "prims", dimension=3)
        sphere = H("geom_primitive", kind="sphere", r="0.01")
        check(sphere["counts"]["n_domains"] == 1, sphere["counts"])
        H.new_model(live, "prims2", dimension=3)
        cone = H("geom_primitive", kind="cone", r="0.01", h="0.02")
        check(cone["counts"]["n_domains"] == 1, cone["counts"])
        H.new_model(live, "prims3", dimension=3)
        torus = H("geom_primitive", kind="torus", rmaj="0.02", rmin="0.005")
        check(torus["counts"]["n_domains"] == 1, torus["counts"])
        H.new_model(live, "prims4", dimension=2)
        circle = H("geom_primitive", kind="circle", r="0.01")
        check(circle["counts"]["n_domains"] == 1, circle["counts"])
        H.new_model(live, "prims5", dimension=1)
        interval = H("geom_primitive", kind="interval", properties={"p": "0 0.1 0.3"})
        check(interval["counts"]["n_domains"] == 2, interval["counts"])

    @run_test("2D axisymmetric geometry creation")
    def _():
        H.new_model(live, "axi2d", dimension=2)
        axi = H("geom_create", geometry="geom_axi", dimension="2Daxi")
        check(axi["axisymmetric"] is True and axi["dimension"] == 2, axi)
        listing = H("geom_list")
        found = [g for g in listing["geometries"] if g["geometry"] == "geom_axi"]
        check(found and found[0]["axisymmetric"] is True, listing)

    @run_test("geom_validate reports invalid fillet geometry")
    def _():
        H.new_model(live, "invalid2d", dimension=2)
        H("geom_primitive", kind="rectangle", size=["1", "0.5"])
        H("geom_fillet", entities={"r1": [1, 2, 3, 4]}, radius=10, build=False)
        invalid = H("geom_validate", build=True)
        check(invalid["valid"] is False,
              f"fillet radius 10 on a 1x0.5 rectangle must fail: {invalid}")
        check(bool(invalid["problems"]) or bool(invalid["build_error"]), invalid)

    @run_test("geom_measure validation errors + feature not found")
    def _():
        H.models.current = live.model
        err = H.fails("geom_measure", entity_dim=5)
        check("invalid" in (err.get("error") or "").lower(), err)
        missing = H.fails("geom_run_feature", tag="nope")
        check(missing["code"] == "feature_not_found", missing)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    print(f"workspace: {_WORKDIR}")
    t0 = time.time()
    H = Harness()
    H.install()
    try:
        with LiveSession("geometry_tools") as live:
            print(f"connected in {live.connect_time:.1f}s (mode={getattr(live, 'mode', '?')})")
            H.models.current = live.model
            tests(H, live)
    except Exception:
        FAILURES.append(("session", traceback.format_exc()))
        traceback.print_exc()
    elapsed = time.time() - t0
    print("-" * 70)
    if FAILURES:
        for name, tb in FAILURES:
            print(f"\nFAILED TEST: {name}\n{tb}")
        print(f"FAIL after {len(FAILURES)} failing test(s) in {elapsed:.1f}s")
        return 1
    print(f"PASS: {len(_CHECKS)} test groups, {len(H.server.tools)} geom tools verified "
          f"in {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
