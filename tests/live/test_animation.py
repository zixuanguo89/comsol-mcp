"""Live test: simulation animation pipeline against real COMSOL 6.4.

What is verified end-to-end (all through the actual MCP tool functions):

1. A 2D transient heat-transfer model (11 stored time steps) is solved, plus a
   parametric sweep study (4 parameter values) in the same model.
2. ``anim_list`` discovers the plot groups and their animation frame modes.
3. ``anim_create`` renders one PNG per time step with a locked colour range and
   composes a **GIF with >= 8 frames** (validated by re-opening it with Pillow)
   and an **MP4 > 5 KB** (validated with imageio/ffmpeg).
4. ``anim_quick`` goes from an expression to a GIF in one call.
5. ``anim_export`` produces a COMSOL-native Animation GIF (>= 2 frames).
6. ``anim_export_frames`` produces a numbered PNG image sequence (>= 5 frames).
7. ``anim_create`` on the parametric-sweep group produces a GIF whose frame count
   equals the number of solutions (4).
8. Post-processing tools: ``anim_add_title``, ``anim_preview`` (frame + contact
   sheet), ``anim_resize``, ``anim_combine``, ``anim_extract_frames``,
   ``anim_convert``, ``media_frames_to_gif``, ``media_frames_to_mp4``,
   ``media_info``, ``media_tools_status``.
9. Failure handling returns structured, actionable errors (maxframes=1, missing
   plot group, missing media file).

Run from the repository root::

    python tests/live/test_animation.py
"""

from __future__ import annotations

import json
import shutil
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "live"))

from harness import LiveSession  # noqa: E402

import comsol_mcp.tools.common as common  # noqa: E402
from comsol_mcp.core import animation as anim_core  # noqa: E402
from comsol_mcp.tools import animation_tools  # noqa: E402

OUT_ROOT = ROOT / "comsol_workspace" / "artifacts" / "animation_test"

#: Collected (kind, path, bytes, frames) tuples reported at the end.
ARTIFACTS: list[dict] = []
CHECKS: list[str] = []


# ---------------------------------------------------------------------------
# Test doubles: bind the tool module directly to the live model, run all tool
# calls inline on this thread (the real server serialises COMSOL via an executor;
# here we already own the COMSOL thread).
# ---------------------------------------------------------------------------
class _InlineExecutor:
    def call(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)


class _FakeModels:
    def __init__(self, model):
        self.model = model

    def get(self, ref=None):
        return self.model


class _FakeApp:
    def __init__(self, model):
        from comsol_mcp.config import settings

        self.settings = settings()
        self.models = _FakeModels(model)
        self.executor = _InlineExecutor()


class _CaptureServer:
    def __init__(self):
        self.tools: dict[str, object] = {}

    def add_tool(self, fn, name=None, title=None, description=None,
                 structured_output=False):
        self.tools[name or fn.__name__] = fn


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    CHECKS.append(message)
    print(f"  [OK] {message}")


def record(kind: str, info: dict, *, expect_frames: int | None = None) -> None:
    path = info.get("path")
    frames = info.get("frames")
    if path is None and info.get("frame_paths"):
        path = info["directory"]
    size = info.get("size")
    if size is None and info.get("frame_paths"):
        size = sum(Path(p).stat().st_size for p in info["frame_paths"])
    ARTIFACTS.append({"kind": kind, "path": path, "size": size, "frames": frames})
    print(f"  [artifact] {kind:12s} frames={frames!s:5s} size={size!s:9s} {path}")
    if expect_frames is not None:
        check(frames == expect_frames,
              f"{kind}: frame count {frames} == expected {expect_frames}")


def expect_error(response: dict, code: str | None, label: str) -> None:
    check(response.get("ok") is False, f"{label}: returns ok=false")
    if code:
        check(response.get("code") == code,
              f"{label}: error code {response.get('code')!r} == {code!r}")
    check(bool(response.get("hint")), f"{label}: actionable hint present")
    print(f"    {label}: {response.get('code')} - {str(response.get('error'))[:100]}")


# ---------------------------------------------------------------------------
# Model setup
# ---------------------------------------------------------------------------
def build_model(model) -> dict:
    """Build heat-transfer transient + parametric studies and two plot groups."""
    jm = model.java
    component = jm.component("comp1")
    geometry = component.geom("geom1")
    rect = geometry.create("r1", "Rectangle")
    rect.set("size", ["0.1", "0.05"])
    geometry.run()
    check(geometry.getNDomains() == 1, "geometry: 2D rectangle with 1 domain")

    physics = component.physics().create("ht", "HeatTransfer", "geom1")
    material = component.material().create("mat1", "Common")
    material.propertyGroup("def").set("thermalconductivity", ["238[W/(m*K)]"])
    material.propertyGroup("def").set("density", ["7850[kg/m^3]"])
    material.propertyGroup("def").set("heatcapacity", ["460[J/(kg*K)]"])
    boundary = physics.create("temp1", "TemperatureBoundary", 1)
    boundary.selection().set([1])
    boundary.set("T0", "Tb")
    jm.param().set("Tb", "400[K]")

    mesh = jm.mesh().create("mesh1", "geom1")
    mesh.autoMeshSize(6)
    mesh.run()
    check(mesh.getNumElem() > 0, f"mesh generated ({mesh.getNumElem()} elements)")

    # --- transient study: 11 time steps 0..10 ---------------------------
    transient = jm.study().create("std1")
    transient.create("time", "Transient")
    transient.feature("time").set("tlist", "range(0,1,10)")
    started = time.time()
    transient.run()
    print(f"  transient study solved in {time.time() - started:.1f}s")

    # --- parametric sweep study: 4 parameter values ---------------------
    sweep = jm.study().create("std2")
    sweep.create("param", "Parametric")
    param_step = sweep.feature("param")
    param_step.set("pname", ["Tb"])
    param_step.set("plistarr", ["300 340 380 420"])
    param_step.set("punit", ["K"])
    sweep.create("stat", "Stationary")
    started = time.time()
    sweep.run()
    print(f"  parametric study solved in {time.time() - started:.1f}s")

    results = jm.result()
    datasets = [str(tag) for tag in results.dataset().tags()]
    check(len(datasets) >= 2, f"datasets created: {datasets}")

    # --- plot groups ----------------------------------------------------
    for tag, dataset in (("pg1", "dset1"), ("pg2", "dset2")):
        group = results.create(tag, "PlotGroup2D")
        surface = group.create("surf1", "Surface")
        surface.set("expr", "T")
        group.set("data", dataset)
        group.run()
    check(True, "plot groups pg1 (transient) and pg2 (parametric) created")
    return {
        "datasets": datasets,
        "solnums": len([tag for tag in jm.sol().tags()]),
    }


# ---------------------------------------------------------------------------
# Test routine
# ---------------------------------------------------------------------------
def run_test(live) -> None:
    started_all = time.time()
    if OUT_ROOT.exists():
        shutil.rmtree(OUT_ROOT)
    frames_root = OUT_ROOT / "frames"
    out_root = OUT_ROOT / "media"
    preview_root = OUT_ROOT / "preview"
    frames_root.mkdir(parents=True, exist_ok=True)
    out_root.mkdir(parents=True, exist_ok=True)
    preview_root.mkdir(parents=True, exist_ok=True)

    model = live.model
    build_model(model)

    fake_app = _FakeApp(model)
    common.APP = fake_app
    server = _CaptureServer()
    animation_tools.register(server, fake_app)
    check(len(server.tools) >= 15, f"animation tools registered ({len(server.tools)})")

    def call(tool: str, **kwargs) -> dict:
        if tool not in server.tools:
            raise AssertionError(f"tool {tool} not registered")
        raw = server.tools[tool](**kwargs)
        return json.loads(raw)

    # ------------------------------------------------------------------
    print("\n[1] media_tools_status")
    status = call("media_tools_status")
    check(status["ok"] and status["gif"] is True, "Pillow/GIF support available")
    check(bool(status.get("ffmpeg")), f"ffmpeg available: {status.get('ffmpeg')}")
    check(status.get("mp4") is True, "MP4 support available (imageio + ffmpeg)")

    # ------------------------------------------------------------------
    print("\n[2] anim_list discovers plot groups and frame modes")
    listing = call("anim_list")
    check(listing["ok"], "anim_list ok")
    check(listing["plotgroup_count"] >= 2, f"anim_list found plot groups ({listing['plotgroup_count']})")
    groups = {group["tag"]: group for group in listing["plotgroups"]}
    check("pg1" in groups and "pg2" in groups, "anim_list reports pg1 and pg2")
    check(groups["pg1"]["mode"] == "time",
          f"pg1 frame mode == time (kind={groups['pg1'].get('solution_kind')})")
    check(groups["pg1"]["count"] == 11, f"pg1 transient frame count == 11 (got {groups['pg1']['count']})")
    check(groups["pg2"]["mode"] == "solutions",
          f"pg2 frame mode == solutions (solnums={groups['pg2'].get('solnums')})")
    check(len(groups["pg2"]["solnums"]) == 4,
          f"pg2 has 4 solutions (got {len(groups['pg2']['solnums'])})")

    # ------------------------------------------------------------------
    print("\n[3] anim_create: transient -> GIF (>=8 frames) + MP4 (>5KB)")
    created = call(
        "anim_create", plotgroup="pg1", formats=["gif", "mp4"], fps=8,
        width=480, height=360, output_directory=str(out_root),
        frames_directory=str(frames_root / "transient"), keep_frames=False,
        title="Transient heat transfer (T)",
    )
    check(created["ok"], "anim_create ok")
    capture = created["frames"]
    check(capture["mode"] == "time", f"anim_create used time mode ({capture['mode']})")
    check(capture["count"] >= 8, f"anim_create rendered >=8 frames ({capture['count']})")
    gif = created.get("gif") or {}
    mp4 = created.get("mp4") or {}
    record("custom GIF", gif)
    check(gif.get("valid") is True, "custom GIF is valid (Pillow re-opened it)")
    check(int(gif.get("frames") or 0) >= 8,
          f"custom GIF has >=8 frames (got {gif.get('frames')})")
    check(int(gif.get("size") or 0) > 1000, f"custom GIF size > 1KB ({gif.get('size')} bytes)")
    record("custom MP4", mp4)
    check(mp4.get("valid") is True, "custom MP4 is valid (imageio re-opened it)")
    check(int(mp4.get("size") or 0) > 5000, f"custom MP4 size > 5KB ({mp4.get('size')} bytes)")
    check(int(mp4.get("frames") or 0) >= 8,
          f"custom MP4 has >=8 frames (got {mp4.get('frames')})")
    check(created.get("primary") == mp4.get("path"), "primary artifact is the MP4")
    preview_path = Path(created["preview"])
    check(preview_path.exists() and preview_path.stat().st_size > 0,
          "preview (first frame PNG) exists")
    check(capture.get("color_range", {}).get("min") is not None,
          "common colour range was computed and locked")
    check(not capture.get("warnings"), f"no frame-pipeline warnings ({capture.get('warnings')})")

    # distinct frames (a real animation must change over time)
    import hashlib
    gif_frames = anim_core.read_media_frames(gif["path"])
    check(len(gif_frames) == int(gif["frames"]),
          f"GIF re-read frame count matches ({len(gif_frames)})")
    digests = {hashlib.sha1(frame.tobytes()).hexdigest() for frame in gif_frames}
    check(len(digests) >= 8,
          f"GIF frames are visually distinct ({len(digests)} unique of {len(gif_frames)})")

    # ------------------------------------------------------------------
    print("\n[4] media_info on the produced GIF/MP4")
    gif_info = call("media_info", path=gif["path"])
    check(gif_info["ok"] and gif_info["frames"] == gif["frames"],
          f"media_info GIF: {gif_info['frames']} frames, {gif_info['width']}x{gif_info['height']}")
    check(gif_info["duration_s"] and gif_info["duration_s"] > 0,
          f"media_info GIF duration {gif_info['duration_s']} s, fps {gif_info['fps']}")
    mp4_info = call("media_info", path=mp4["path"])
    check(mp4_info["ok"] and int(mp4_info["frames"] or 0) >= 8,
          f"media_info MP4: {mp4_info['frames']} frames, fps {mp4_info['fps']}")

    # ------------------------------------------------------------------
    print("\n[5] anim_quick: expression -> GIF in one call")
    quick = call("anim_quick", expression="T", plot_type="surface2d",
                 dataset="dset1", formats=["gif"], fps=8, width=480, height=360,
                 output_directory=str(out_root),
                 frames_directory=str(frames_root / "quick"),
                 title="T (quick animation)")
    check(quick["ok"], "anim_quick ok")
    quick_gif = quick.get("gif") or {}
    record("quick GIF", quick_gif)
    check(quick_gif.get("valid") is True, "anim_quick GIF valid")
    check(int(quick_gif.get("frames") or 0) >= 8,
          f"anim_quick GIF has >=8 frames (got {quick_gif.get('frames')})")
    check(quick.get("expression") == "T", "anim_quick reports the expression")

    # ------------------------------------------------------------------
    print("\n[6] anim_export: COMSOL-native Animation GIF")
    native = call("anim_export", plotgroup="pg1", format="gif", fps=5,
                  maxframes=11, width=480, height=360,
                  output=str(out_root / "native_transient.gif"))
    check(native["ok"], "anim_export ok")
    record("native GIF", native)
    check(native.get("valid") is True, "native GIF valid")
    check(int(native.get("frames") or 0) >= 2,
          f"native GIF has >=2 frames (got {native.get('frames')})")
    check(Path(native["path"]).stat().st_size > 1000,
          f"native GIF size > 1KB ({native.get('size')} bytes)")

    # ------------------------------------------------------------------
    print("\n[7] anim_export_frames: native image sequence (>=5 PNGs)")
    sequence = call("anim_export_frames", plotgroup="pg1", maxframes=11,
                    width=480, height=360,
                    directory=str(frames_root / "native_sequence"))
    check(sequence["ok"], "anim_export_frames ok")
    record("native frames", sequence)
    check(sequence["frames"] >= 5,
          f"native image sequence has >=5 frames ({sequence['frames']})")
    check(all(Path(p).exists() for p in sequence["frame_paths"]),
          "all native image-sequence frames exist")
    check(all(Path(p).suffix.lower() == ".png" for p in sequence["frame_paths"]),
          "native image-sequence frames are PNG files")

    # ------------------------------------------------------------------
    print("\n[8] anim_create on parametric sweep -> GIF with 4 frames")
    sweep_gif = call("anim_create", plotgroup="pg2", formats=["gif"], fps=4,
                     width=480, height=360, mode="auto",
                     output_directory=str(out_root),
                     frames_directory=str(frames_root / "parametric"),
                     title="Parametric sweep Tb = 300..420 K")
    check(sweep_gif["ok"], "anim_create (parametric) ok")
    sweep_capture = sweep_gif["frames"]
    check(sweep_capture["mode"] == "solutions",
          f"parametric animation used solutions mode ({sweep_capture['mode']})")
    record("parametric GIF", sweep_gif.get("gif") or {}, expect_frames=4)
    check(len(sweep_capture["warnings"]) == 0,
          f"parametric frames have no warnings ({sweep_capture['warnings']})")
    sweep_frames = anim_core.read_media_frames((sweep_gif.get("gif") or {})["path"])
    sweep_digests = {hashlib.sha1(frame.tobytes()).hexdigest() for frame in sweep_frames}
    check(len(sweep_frames) == 4, f"parametric GIF has exactly 4 frames ({len(sweep_frames)})")
    check(len(sweep_digests) >= 3,
          f"parametric GIF frames differ per parameter value ({len(sweep_digests)} unique)")

    # ------------------------------------------------------------------
    print("\n[9] post-processing: title, preview, resize, combine, extract, convert")
    titled = call("anim_add_title", source=gif["path"],
                  title="COMSOL heat transfer", output=str(out_root / "custom_titled.gif"))
    check(titled["ok"] and titled["frames"] == gif["frames"],
          f"anim_add_title kept frame count ({titled['frames']})")
    record("titled GIF", titled)

    preview = call("anim_preview", source=gif["path"],
                   output=str(preview_root / "gif_contact_sheet.png"),
                   contact_sheet=True, columns=4, max_frames=12)
    check(preview["ok"] and Path(preview["preview"]["path"]).exists(),
          "anim_preview first frame exists")
    sheet = preview["contact_sheet"]
    check(sheet["frames"] >= 8 and Path(sheet["path"]).exists(),
          f"anim_preview contact sheet built ({sheet['frames']} frames, {sheet['sheet_width']}x{sheet['sheet_height']})")
    record("contact sheet", sheet)

    resized = call("anim_resize", source=gif["path"], width=240,
                   output=str(out_root / "custom_resized.gif"))
    check(resized["ok"] and resized["width"] == 240,
          f"anim_resize width == 240 ({resized['width']}x{resized['height']})")
    record("resized GIF", resized)

    combined = call("anim_combine",
                    inputs=[gif["path"], native["path"]],
                    output=str(out_root / "combined.gif"))
    check(combined["ok"], "anim_combine ok")
    check(combined["frames"] == gif["frames"] + native["frames"],
          f"combined frames == {gif['frames']} + {native['frames']} = {combined['frames']}")
    record("combined GIF", combined)

    extracted = call("anim_extract_frames", source=gif["path"],
                     directory=str(frames_root / "extracted"), max_frames=5)
    check(extracted["ok"] and extracted["count"] == 5,
          f"anim_extract_frames extracted 5 PNGs ({extracted['count']})")

    converted = call("anim_convert", source=gif["path"],
                     output=str(out_root / "converted.gif2mp4.mp4"))
    check(converted["ok"] and converted["valid"] is True,
          f"anim_convert GIF -> MP4 valid ({converted['size']} bytes)")
    record("converted MP4", converted)

    frames_gif = call("media_frames_to_gif", frames=extracted["frames"],
                      output=str(out_root / "from_extracted_frames.gif"), fps=8)
    check(frames_gif["ok"] and frames_gif["frames"] == 5,
          f"media_frames_to_gif from 5 PNG frames ({frames_gif['frames']})")
    record("frames->GIF", frames_gif)

    frames_mp4 = call("media_frames_to_mp4", frames=extracted["frames"],
                      output=str(out_root / "from_extracted_frames.mp4"), fps=8)
    check(frames_mp4["ok"] and frames_mp4["frames"] == 5,
          f"media_frames_to_mp4 from 5 PNG frames ({frames_mp4['frames']})")
    record("frames->MP4", frames_mp4)

    # ------------------------------------------------------------------
    print("\n[10] failure handling: actionable structured errors")
    bad_max = call("anim_export", plotgroup="pg1", format="gif", maxframes=1)
    expect_error(bad_max, "export_error", "anim_export maxframes=1")

    missing_group = call("anim_create", plotgroup="does_not_exist_1")
    expect_error(missing_group, "node_not_found", "anim_create missing plot group")

    missing_media = call("media_info", path=str(OUT_ROOT / "nope.gif"))
    expect_error(missing_media, "export_error", "media_info missing file")

    # ------------------------------------------------------------------
    print("\n[11] anim_list sees the native animation feature; anim_remove cleans it up")
    listing2 = call("anim_list")
    check(listing2["animation_count"] >= 2,
          f"anim_list reports native animation features ({listing2['animation_count']})")
    tags = [item["tag"] for item in listing2["animations"]]
    removed_tag = tags[-1]
    removed = call("anim_remove", tag=removed_tag)
    check(removed.get("ok") is True and removed_tag not in removed.get("remaining", []),
          f"anim_remove removed '{removed_tag}' (response: {json.dumps(removed)[:240]})")
    leftovers = [tag for tag in removed.get("remaining", []) if str(tag).startswith("animimg")]
    check(not leftovers,
          f"frame rendering cleaned up its temporary Image exports ({leftovers})")

    # ------------------------------------------------------------------
    elapsed = time.time() - started_all
    print(f"\n{len(CHECKS)} checks passed in {elapsed:.1f}s")
    print("\nArtifacts:")
    for art in ARTIFACTS:
        print(f"  {art['kind']:14s} frames={art['frames']!s:5s} bytes={art['size']!s:9s} {art['path']}")


def main() -> int:
    print("=" * 78)
    print("COMSOL animation live test")
    print("=" * 78)
    started = time.time()
    failures: list[str] = []
    try:
        with LiveSession("animation", dimension=2) as live:
            print(f"connected in {live.connect_time:.1f}s (mode: {live.mode})")
            run_test(live)
    except Exception:
        failures.append(traceback.format_exc())
    total = time.time() - started
    print()
    print("=" * 78)
    if failures:
        print(f"FAIL in {total:.1f}s")
        print("\n".join(failures))
        return 1
    print(f"PASS in {total:.1f}s — {len(CHECKS)} checks, {len(ARTIFACTS)} artifacts")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
