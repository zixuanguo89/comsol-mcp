"""Live test: plotting, image export, file export and report generation.

Runs against a REAL COMSOL 6.4 session (private isolated server by default via
``tests/live/harness.py``; set ``COMSOL_TEST_SHARED=1`` to use the shared
dev server).  The test builds and solves a small 3D heat-transfer block
directly with the clientapi, then exercises:

1. ``core.plotting``: plot group + feature creation, property editing, rendering,
   3D surface / 2D cut-plane / 1D line-graph images (validated with Pillow),
   slice / isosurface / contour / arrow / volume plots, attributes, plot data
   to CSV, multi-group image export, jpeg/bmp/eps formats.
2. ``tools.plot_tools`` and ``tools.export_tools`` through the MCP tool layer
   (in-process App wired to the live client): plot_* tools, mesh STL / native
   export (vtu documented as unsupported), geometry STL/STEP export, model
   .mph/.java export, Plot/Touchstone export feature creation, report
   HTML/DOCX generation.

Artifacts are written under ``comsol_workspace/`` (core-level files to
``test_plots_artifacts/``, tool-level files to the configured artifact root).

Usage::

    python tests/live/test_plots.py

Prints one PASS/FAIL line per assertion and a final summary.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("COMSOL_MCP_WORKDIR", str(ROOT / "comsol_workspace"))
sys.path.insert(0, str(ROOT / "tests" / "live"))

from harness import LiveSession  # noqa: E402
from PIL import Image as PILImage  # noqa: E402

from comsol_mcp.core import plotting  # noqa: E402
from comsol_mcp.core.jutil import jset, tags_of  # noqa: E402

ART = ROOT / "comsol_workspace" / "test_plots_artifacts"
ART.mkdir(parents=True, exist_ok=True)

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(condition), detail))
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f"  ({detail})" if detail else ""))
    return bool(condition)


def section(title: str) -> None:
    print(f"\n===== {title} =====")


def image_info(path: Path) -> tuple[int, int, str]:
    """Return (width, height, format) for a raster image via Pillow."""
    with PILImage.open(path) as image:
        image.load()
        return image.size[0], image.size[1], image.format or ""


def solved_model(jm) -> dict:
    """Build + solve a small 3D heat-transfer block (0.1 m cube, 400 K / flux)."""
    comp = jm.component("comp1")
    geom = comp.geom("geom1")
    block = geom.create("blk1", "Block")
    block.set("size", ["0.1", "0.1", "0.1"])
    geom.run()

    comp.physics().create("ht", "HeatTransfer", "geom1")
    ht = comp.physics("ht")
    temp = ht.create("temp1", "TemperatureBoundary", 2)  # 3D boundaries -> dim 2
    temp.selection().set([1])
    jset(temp, "T0", "400[K]")
    flux = ht.create("hf1", "HeatFluxBoundary", 2)
    flux.selection().set([2])
    jset(flux, "q0", "1e4[W/m^2]")

    material = comp.material().create("mat1", "Common")
    model_props = material.propertyGroup("def")
    jset(model_props, "thermalconductivity", ["238[W/(m*K)]"])
    jset(model_props, "density", ["2700[kg/m^3]"])
    jset(model_props, "heatcapacity", ["900[J/(kg*K)]"])

    mesh = comp.mesh().create("mesh1", "geom1")
    mesh.autoMeshSize(5)
    mesh.run()

    study = jm.study().create("std1")
    study.create("stat", "Stationary")
    t0 = time.time()
    study.run()
    solve_s = time.time() - t0

    # Datasets for 2D cut-plane and 1D cut-line plots (the dataset_* tools are
    # owned by the results module; here they are created directly for the test).
    result = jm.result()
    cut_plane = result.dataset().create("cpl1", "CutPlane")
    jset(cut_plane, "quickplane", "xy")
    jset(cut_plane, "quickz", "0.05")
    cut_line = result.dataset().create("cln1", "CutLine3D")
    jset(cut_line, "genpoints", [["0", "0", "0.05"], ["0.1", "0.1", "0.05"]])

    return {
        "domains": geom.getNDomains(),
        "boundaries": geom.getNBoundaries(),
        "elements": mesh.getNumElem(),
        "solve_s": round(solve_s, 2),
        "datasets": [str(t) for t in tags_of(result.dataset())],
    }


def jload(raw: str) -> dict:
    """Parse the JSON string returned by an MCP tool."""
    try:
        return json.loads(raw)
    except Exception:
        return {"ok": False, "error": f"tool returned non-JSON: {raw[:300]}"}


# ---------------------------------------------------------------------------
# A. core.plotting (the API shared with the animation tools)
# ---------------------------------------------------------------------------
def test_core_plotting(model) -> None:
    section("A. core.plotting 鈥?3D / 2D / 1D images")

    group = plotting.create_plot_group(model, "PlotGroup3D", tag="pg_3d",
                                       dataset="dset1", title="Temperature (K)")
    check("create_plot_group(PlotGroup3D) returns tag", group["tag"] == "pg_3d",
          f"tag={group['tag']}")

    feature = plotting.add_plot_feature(
        model, "pg_3d", "Surface", tag="surf1", expression="T",
        properties={"colortable": "ThermalLight"})
    check("add_plot_feature(Surface, expr=T)",
          feature["type"] == "Surface" and feature["expr"] == "T",
          f"type={feature['type']} expr={feature['expr']!r}")

    groups = plotting.list_plot_groups(model)
    check("list_plot_groups contains pg_3d",
          any(g["tag"] == "pg_3d" for g in groups), f"{len(groups)} groups")
    feats = plotting.list_plot_features(model, "pg_3d")
    check("list_plot_features contains surf1",
          any(f["tag"] == "surf1" for f in feats), f"{len(feats)} features")

    rendered = plotting.run_plot(model, "pg_3d")
    check("run_plot(pg_3d)", rendered.get("ran") is True,
          f"{rendered.get('elapsed_ms')} ms")

    path3d = ART / "plot_3d_surface.png"
    info3d = plotting.export_plot_image(model, "pg_3d", path3d,
                                        width=800, height=600)
    dims = image_info(path3d) if path3d.exists() else (0, 0, "")
    check("3D surface PNG > 10 KB", info3d["size"] > 10240,
          f"{info3d['size']} bytes path={path3d}")
    check("3D surface PNG dims == 800x600 (Pillow)",
          dims[0] == 800 and dims[1] == 600 and dims[2] == "PNG",
          f"dims={dims[:2]} format={dims[2]}")

    updated = plotting.set_plot_properties(
        model, "pg_3d", {"colorlegend": "off", "rangecoloractive": "on",
                         "rangecolormin": "399", "rangecolormax": "402"},
        feature="surf1")
    check("set_plot_properties on surface attribute",
          len(updated["updated"]) == 4, f"updated={updated['updated']}")

    # --- 2D cut-plane surface ---
    group2d = plotting.create_plot_group(model, "PlotGroup2D", tag="pg_2d",
                                         dataset="cpl1", title="T on cut plane")
    plotting.add_plot_feature(model, "pg_2d", "Surface", tag="surf2d", expression="T")
    plotting.run_plot(model, "pg_2d")
    path2d = ART / "plot_2d_cutplane.png"
    info2d = plotting.export_plot_image(model, "pg_2d", path2d, width=640, height=480)
    dims2 = image_info(path2d) if path2d.exists() else (0, 0, "")
    check("2D cut-plane PNG > 10 KB", info2d["size"] > 10240,
          f"{info2d['size']} bytes path={path2d}")
    check("2D cut-plane PNG dims == 640x480", dims2[:2] == (640, 480), f"dims={dims2[:2]}")

    # Height attribute belongs under a 2D surface feature.
    height = plotting.add_plot_feature(model, "pg_2d", "Height", parent="surf2d")
    check("2D Surface Height attribute created", height["type"] == "Height",
          f"tag={height['tag']}")

    # --- 1D line graph from a CutLine3D dataset ---
    group1d = plotting.create_plot_group(model, "PlotGroup1D", tag="pg_1d",
                                         dataset="cln1", title="T along edge")
    plotting.add_plot_feature(model, "pg_1d", "LineGraph", tag="lngr1",
                              expression="T")
    plotting.run_plot(model, "pg_1d")
    path1d = ART / "plot_1d_cutline.png"
    info1d = plotting.export_plot_image(model, "pg_1d", path1d, width=800, height=600)
    dims1 = image_info(path1d) if path1d.exists() else (0, 0, "")
    check("1D line-graph PNG > 10 KB", info1d["size"] > 10240,
          f"{info1d['size']} bytes path={path1d}")
    check("1D line-graph PNG dims == 800x600", dims1[:2] == (800, 600), f"dims={dims1[:2]}")

    data = plotting.get_plot_data(model, "pg_1d")
    check("get_plot_data(LineGraph) returns data vectors",
          data["n_arrays"] >= 1 and data["n_points"] > 10,
          f"labels={data['labels']} n_points={data['n_points']}")
    csv = plotting.export_plot_data_csv(model, "pg_1d", ART / "plot_data_1d.csv")
    check("plot data CSV written", csv["rows"] > 10 and Path(csv["path"]).exists(),
          f"rows={csv['rows']} cols={csv['columns']} size={csv['size']}")

    # --- other 3D plot types (separate groups so one failure is isolated) ---
    section("A2. core.plotting 鈥?slice / isosurface / contour / arrow / volume")
    type_specs = [
        ("Slice", "T", "pg_slice"),
        ("Isosurface", "T", "pg_iso"),
        ("Contour", "T", "pg_contour"),
        ("ArrowSurface", "ht.dfluxx,ht.dfluxy,ht.dfluxz", "pg_arrow"),
        ("Volume", "T", "pg_volume"),
    ]
    for feature_type, expression, tag in type_specs:
        try:
            plotting.create_plot_group(model, "PlotGroup3D", tag=tag, dataset="dset1")
            plotting.add_plot_feature(model, tag, feature_type, expression=expression)
            plotting.run_plot(model, tag)
            image_path = ART / f"plot_{feature_type.lower()}.png"
            info = plotting.export_plot_image(model, tag, image_path,
                                              width=480, height=360)
            check(f"3D {feature_type} renders + exports",
                  info["size"] > 8192, f"{info['size']} bytes path={image_path}")
        except Exception as exc:  # noqa: BLE001 - report the failure, keep going
            check(f"3D {feature_type} renders + exports", False,
                  f"{type(exc).__name__}: {str(exc).splitlines()[-1][:160]}")

    # --- streamline: renders, but a heat-flux field has no streamlines ---
    try:
        plotting.create_plot_group(model, "PlotGroup3D", tag="pg_stream", dataset="dset1")
        plotting.add_plot_feature(model, "pg_stream", "Streamline",
                                  expression="ht.dfluxx,ht.dfluxy,ht.dfluxz")
        plotting.run_plot(model, "pg_stream")
        info = plotting.export_plot_image(model, "pg_stream",
                                          ART / "plot_streamline.png",
                                          width=480, height=360)
        check("Streamline plot renders (no streamlines on heat flux field)",
              info["size"] > 0,
              f"{info['size']} bytes 鈥?expected small, heat flux is not a velocity field")
    except Exception as exc:  # noqa: BLE001
        check("Streamline plot renders (no streamlines on heat flux field)", False,
              f"{type(exc).__name__}: {str(exc).splitlines()[-1][:160]}")

    # --- attribute features under a 3D surface ---
    section("A3. core.plotting 鈥?attributes, quick plot, formats, multi-export")
    for attribute in ("Deform", "Filter", "Transparency"):
        try:
            created = plotting.add_plot_feature(model, "pg_3d", attribute,
                                                parent="surf1")
            check(f"attribute {attribute} under 3D Surface",
                  created["type"] == attribute, f"tag={created['tag']}")
        except Exception as exc:  # noqa: BLE001
            check(f"attribute {attribute} under 3D Surface", False,
                  str(exc).splitlines()[-1][:140])

    quick = plotting.plot_quick(model, "T", plot_type="surface",
                                width=500, height=400,
                                path=ART / "plot_quick_surface.png",
                                title="plot_quick surface")
    quick_dims = image_info(Path(quick["path"])) if Path(quick["path"]).exists() \
        else (0, 0, "")
    check("plot_quick(surface) PNG dims == 500x400",
          quick["valid"] and quick_dims[:2] == (500, 400),
          f"size={quick['size']} dims={quick_dims[:2]} path={quick['path']}")

    multi = plotting.export_plot_images(model, ["pg_3d", "pg_2d"],
                                        directory=ART / "multi")
    check("multi-plotgroup image export", len(multi) == 2 and
          all(m["valid"] for m in multi),
          f"{[(m['plotgroup'], m['size']) for m in multi]}")

    jpeg = plotting.export_plot_image(model, "pg_3d", ART / "format_test.jpg",
                                      width=320, height=240, imagetype="jpeg")
    jpeg_dims = image_info(Path(jpeg["path"]))
    check("JPEG image export", jpeg["valid"] and jpeg_dims[2] == "JPEG" and
          jpeg_dims[:2] == (320, 240), f"dims={jpeg_dims[:2]} size={jpeg['size']}")
    bmp = plotting.export_plot_image(model, "pg_3d", ART / "format_test.bmp",
                                     width=320, height=240, imagetype="bmp")
    bmp_dims = image_info(Path(bmp["path"]))
    check("BMP image export", bmp["valid"] and bmp_dims[2] == "BMP",
          f"dims={bmp_dims[:2]} size={bmp['size']}")
    eps = plotting.export_plot_image(model, "pg_1d", ART / "format_test.eps",
                                     imagetype="eps")
    check("EPS image export (1D plot group)", eps["valid"] and eps["size"] > 1000,
          f"{eps['size']} bytes")
    try:
        gltf = plotting.export_plot_image(model, "pg_3d", ART / "format_test.gltf",
                                          imagetype="gltf")
        check("GLTF 3D image export (COMSOL appends .glb to the filename)",
              gltf["valid"] and gltf["size"] > 1000,
              f"{gltf['size']} bytes path={gltf['path']}")
    except Exception as exc:  # noqa: BLE001 - report limitation instead of failing
        check("GLTF 3D image export (COMSOL appends .glb to the filename)", False,
              f"{type(exc).__name__}: {str(exc).splitlines()[-1][:140]}")

    # --- polar / smith groups and removal ---
    for group_type, tag in [("PolarGroup", "pg_polar"), ("SmithGroup", "pg_smith")]:
        try:
            created = plotting.create_plot_group(model, group_type, tag=tag)
            check(f"create_plot_group({group_type})",
                  created["type"] == group_type, f"tag={created['tag']}")
        except Exception as exc:  # noqa: BLE001
            check(f"create_plot_group({group_type})", False,
                  str(exc).splitlines()[-1][:140])
    plotting.create_plot_group(model, "PlotGroup3D", tag="pg_tmp_remove")
    removed = plotting.remove_plot_group(model, "pg_tmp_remove")
    check("remove_plot_group", removed["removed"] == "pg_tmp_remove" and
          all(g["tag"] != "pg_tmp_remove" for g in plotting.list_plot_groups(model)))


# ---------------------------------------------------------------------------
# B. MCP tool layer (plot_tools / export_tools)
# ---------------------------------------------------------------------------
def wire_tools(live) -> tuple[Any, dict]:
    """Build the MCP server, wire its App to the live client and return tool fns.

    The tool modules register their functions inside ``register(server, app)``;
    the callables are obtained from the server's tool registry so the test drives
    the same objects MCP clients see, sharing the already-connected live client
    (one JVM per process).
    """
    from comsol_mcp.server import build_server
    from comsol_mcp.tools import common as tool_common

    server = build_server()
    app = tool_common.app()
    app.session._client = live.client  # share the live client
    app.session.state = "connected"
    app.models._register(live.model, name=live.model.name())
    tools = {name: tool.fn for name, tool in server._tool_manager._tools.items()}
    return app, tools


def test_plot_tools(app, tools: dict, model_name: str) -> None:
    section("B. plot_tools 鈥?MCP tool layer")

    raw = tools["plot_types"]()
    data = jload(raw)
    check("plot_types lists group/feature/quick types",
          data.get("ok") and "PlotGroup3D" in data["plot_group_types"]
          and "surface" in data["quick_plot_types"],
          f"{len(data.get('plot_group_types', []))} group types")

    listing = jload(tools["plot_list"]())
    check("plot_list contains pg_3d",
          listing.get("ok") and any(g["tag"] == "pg_3d"
                                    for g in listing["plotgroups"]))

    features = jload(tools["plot_features"]("pg_3d"))
    check("plot_features(pg_3d) lists surf1",
          features.get("ok") and any(f["tag"] == "surf1"
                                     for f in features["features"]))

    created = jload(tools["plot_group_create"](
        "PlotGroup3D", tag="pg_tool", dataset="dset1", title="Tool plot"))
    check("plot_group_create tool", created.get("ok") and created["tag"] == "pg_tool")

    added = jload(tools["plot_add_feature"](
        "pg_tool", "Surface", expr="T", properties={"colortable": "Rainbow"}))
    check("plot_add_feature tool", added.get("ok") and added["type"] == "Surface")

    props = jload(tools["plot_set_properties"]("pg_tool", {"showlegends": "off"}))
    check("plot_set_properties tool", props.get("ok") and
          "showlegends" in props.get("updated", []))

    ran = jload(tools["plot_run"]("pg_tool"))
    check("plot_run tool", ran.get("ok") and ran.get("ran") is True)

    image = jload(tools["plot_export_image"]("pg_tool", width=640, height=480))
    tool_png = Path(image["path"]) if image.get("ok") else None
    dims = image_info(tool_png) if tool_png and tool_png.exists() else (0, 0, "")
    check("plot_export_image tool 640x480 PNG",
          image.get("ok") and image["valid"] and dims[:2] == (640, 480)
          and image["size"] > 10240,
          f"size={image.get('size')} dims={dims[:2]} path={image.get('path')}")

    quick = jload(tools["plot_quick"]("T", plot_type="volume",
                                        width=400, height=300))
    quick_path = Path(quick["path"]) if quick.get("ok") else None
    quick_dims = image_info(quick_path) if quick_path and quick_path.exists() \
        else (0, 0, "")
    check("plot_quick tool (volume) 400x300 PNG",
          quick.get("ok") and quick_dims[:2] == (400, 300) and quick["size"] > 10240,
          f"size={quick.get('size')} dims={quick_dims[:2]} path={quick.get('path')}")

    plot_data = jload(tools["plot_export_plot_data"]("pg_1d"))
    check("plot_export_plot_data tool writes CSV",
          plot_data.get("ok") and plot_data["rows"] > 10
          and Path(plot_data["path"]).exists(),
          f"rows={plot_data.get('rows')} size={plot_data.get('size')}")

    attached = jload(tools["plot_attach_dataset"]("pg_tool", "cpl1"))
    check("plot_attach_dataset tool", attached.get("ok") and
          attached["dataset"] == "cpl1")
    tools["plot_attach_dataset"]("pg_tool", "dset1")  # restore

    get_props = jload(tools["plot_properties"]("pg_3d", feature="surf1"))
    check("plot_properties tool returns live properties",
          get_props.get("ok") and get_props["properties"].get("expr") == "T")


def test_export_tools(app, tools: dict, model_name: str) -> None:
    section("C. export_tools 鈥?mesh / geometry / model / export features")
    from comsol_mcp.tools import export_tools

    types = jload(tools["export_types"]())
    check("export_types tool", types.get("ok") and
          "stlbin" in types["mesh_export_types"],
          f"mesh types={types.get('mesh_export_types')}")

    listing = jload(tools["export_list"]())
    check("export_list tool", listing.get("ok") and
          listing["meshes"] and listing["geometries"] is not None)

    stl = jload(tools["export_mesh"]("mesh1", type="stl",
                                         path=str(ART / "mesh_export.stl")))
    stl_path = Path(stl["path"]) if stl.get("ok") else None
    check("export_mesh STL file non-trivial",
          stl.get("ok") and stl_path.exists() and stl["size"] > 1024,
          f"{stl.get('size')} bytes path={stl.get('path')}")

    native = jload(tools["export_mesh"](
        "mesh1", type="nativeascii", path=str(ART / "mesh_export.mphtxt")))
    check("export_mesh nativeascii (.mphtxt)",
          native.get("ok") and Path(native["path"]).stat().st_size > 1024,
          f"{native.get('size')} bytes path={native.get('path')}")

    vtu = jload(tools["export_mesh"](
        "mesh1", type="vtu", path=str(ART / "mesh_export.vtu")))
    check("export_mesh vtu returns actionable unsupported error",
          vtu.get("ok") is False and vtu.get("code") == "unsupported_export_type",
          f"code={vtu.get('code')} hint={str(vtu.get('hint'))[:80]}")

    geom_stl = jload(tools["export_geometry"](
        "stl", path=str(ART / "geometry_export.stl")))
    check("export_geometry STL file non-trivial",
          geom_stl.get("ok") and Path(geom_stl["path"]).stat().st_size > 100,
          f"{geom_stl.get('size')} bytes path={geom_stl.get('path')}")

    geom_step = jload(tools["export_geometry"](
        "step", path=str(ART / "geometry_export.step")))
    step_path = Path(geom_step["path"]) if geom_step.get("ok") else None
    step_size = step_path.stat().st_size if step_path and step_path.exists() else 0
    check("export_geometry STEP file non-trivial", geom_step.get("ok") and step_size > 100,
          f"{step_size} bytes path={geom_step.get('path')}")

    mph = jload(tools["export_model_file"](path=str(ART / "test_plots.mph")))
    check("export_model_file .mph saved (>1 MB)",
          mph.get("ok") and mph["size"] > 1_000_000,
          f"{mph.get('size')} bytes path={mph.get('path')}")

    java = jload(tools["export_model_java"](path=str(ART / "test_plots_model.java")))
    check("export_model_java .java saved",
          java.get("ok") and Path(java["path"]).stat().st_size > 100,
          f"{java.get('size')} bytes path={java.get('path')} "
          f"first_line={str(java.get('first_line'))[:60]!r}")

    # Plot export feature: creation must work; running may depend on the model.
    try:
        result = jload(tools["export_plot"]("plotexp1", plotgroup="pg_3d"))
        check("export_plot feature creation", result.get("ok") or
              result.get("code") in ("export_error", "unsupported_export_type"),
              f"ok={result.get('ok')} code={result.get('code')}")
    except Exception as exc:  # noqa: BLE001
        check("export_plot feature creation", False,
              f"{type(exc).__name__}: {str(exc).splitlines()[-1][:160]}")

    # Touchstone: creation only (no RF model here) 鈥?document the limitation.
    try:
        result = jload(tools["export_touchstone"]("touch_exp", run=False))
        check("export_touchstone feature creation (RF data needed to run)",
              result.get("ok") and "properties" in result,
              f"props={len(result.get('properties', {}))}")
    except Exception as exc:  # noqa: BLE001
        check("export_touchstone feature creation (RF data needed to run)", False,
              f"{type(exc).__name__}: {str(exc).splitlines()[-1][:160]}")

    removed = jload(tools["export_remove"]("plotexp1"))
    check("export_remove", removed.get("ok") and "plotexp1" in removed.get("removed", ""))


def test_report_tools(app, tools: dict, model_name: str) -> None:
    section("D. report_* 鈥?HTML and DOCX generation")
    from comsol_mcp.tools import export_tools

    created = jload(tools["report_create"]("rpt1", template="default",
                                               format="html"))
    check("report_create html report", created.get("ok") and created["tag"] == "rpt1",
          f"format={created.get('format')} template={created.get('template')}")

    sec = jload(tools["report_add_section"]("rpt1", heading="Results"))
    check("report_add_section(Section)", sec.get("ok") and sec["type"] == "Section",
          f"tag={sec.get('tag')} heading={sec.get('heading')}")

    content_plot = jload(tools["report_add_content"](
        "rpt1", sec["tag"], content_type="PlotGroup", noderef="pg_3d"))
    check("report_add_content(PlotGroup)", content_plot.get("ok") and
          content_plot.get("noderef") == "pg_3d")
    content_mesh = jload(tools["report_add_content"](
        "rpt1", sec["tag"], content_type="Mesh", noderef="mesh1"))
    check("report_add_content(Mesh)", content_mesh.get("ok"))
    content_text = jload(tools["report_add_content"](
        "rpt1", sec["tag"], content_type="Text",
        text="3D steady heat transfer test report"))
    check("report_add_content(Text)", content_text.get("ok"))

    html = jload(tools["report_generate"]("rpt1", path=str(ART / "report.html")))
    html_path = Path(html["path"]) if html.get("ok") else None
    html_size = html_path.stat().st_size if html_path and html_path.exists() else 0
    html_head = html_path.read_bytes()[:200].lower() if html_path and html_path.exists() \
        else b""
    check("report_generate HTML file (valid HTML markup, non-zero)",
          html.get("ok") and html_size > 1024 and b"<html" in html_head,
          f"{html_size} bytes path={html.get('path')}")
    check("HTML report created asset directory with images",
          bool(html.get("assets")),
          f"assets_dir={html.get('assets_dir')} n={len(html.get('assets') or [])}")

    docx_created = jload(tools["report_create"]("rpt2", format="docx"))
    check("report_create docx report", docx_created.get("ok"))
    docx_sec = jload(tools["report_add_section"]("rpt2", heading="Results"))
    tools["report_add_content"]("rpt2", docx_sec["tag"],
                                    content_type="PlotGroup", noderef="pg_3d")
    tools["report_add_content"]("rpt2", docx_sec["tag"],
                                    content_type="Geometry", noderef="geom1")
    docx = jload(tools["report_generate"]("rpt2", path=str(ART / "report.docx")))
    docx_path = Path(docx["path"]) if docx.get("ok") else None
    docx_size = docx_path.stat().st_size if docx_path and docx_path.exists() else 0
    magic = b""
    if docx_path and docx_path.exists():
        magic = docx_path.read_bytes()[:2]
    check("report_generate DOCX file (valid ZIP magic 'PK')",
          docx.get("ok") and docx_size > 10240 and magic == b"PK",
          f"{docx_size} bytes path={docx.get('path')}")

    bad_template = jload(tools["report_create"]("rpt_bad", template="brief"))
    check("legacy template 'brief' rejected with actionable error (COMSOL 6.4)",
          bad_template.get("ok") is False and
          bad_template.get("code") == "invalid_report_template",
          f"code={bad_template.get('code')} hint={str(bad_template.get('hint'))[:90]}")

    bad_format = jload(tools["report_generate"]("rpt1", format="pdf",
                                                    path=str(ART / "report.pdf")))
    check("PDF report format rejected with actionable error (clientapi: html/docx only)",
          bad_format.get("ok") is False and
          bad_format.get("code") == "invalid_report_format",
          f"code={bad_format.get('code')}")

    listing = jload(tools["report_list"]())
    check("report_list lists generated reports",
          listing.get("ok") and {r["tag"] for r in listing["reports"]} >= {"rpt1", "rpt2"},
          f"reports={[r['tag'] for r in listing.get('reports', [])]}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> int:
    failures: list[str] = []
    t_start = time.time()
    try:
        with LiveSession("plots") as live:
            print(f"COMSOL mode: {live.mode}  connect_time={live.connect_time:.1f}s")
            jm = live.model.java
            model = live.model

            section("0. model build + stationary solve")
            stats = solved_model(jm)
            check("3D block geometry built", stats["domains"] == 1 and
                  stats["boundaries"] == 6,
                  f"domains={stats['domains']} boundaries={stats['boundaries']}")
            check("mesh generated", stats["elements"] > 100,
                  f"{stats['elements']} elements")
            check("stationary heat-transfer solve created dset1 solution",
                  "dset1" in stats["datasets"],
                  f"solve={stats['solve_s']}s datasets={stats['datasets']}")

            test_core_plotting(model)

            # Tool layer: share the live client through the MCP App context.
            app, tools = wire_tools(live)
            model_name = live.model.name()
            test_plot_tools(app, tools, model_name)
            test_export_tools(app, tools, model_name)
            test_report_tools(app, tools, model_name)
    except Exception:  # noqa: BLE001 - surface the whole failure and fail the run
        failures.append(traceback.format_exc())

    runtime = time.time() - t_start
    total = len(CHECKS)
    failed = [name for name, ok, _ in CHECKS if not ok]
    print(f"\n{'=' * 74}")
    print(f"checks: {total}  passed: {total - len(failed)}  failed: {len(failed)}")
    if failed:
        print("FAILED checks:")
        for name in failed:
            print(f"  - {name}")
    print(f"runtime: {runtime:.1f}s")
    if failures:
        print("EXCEPTIONS:")
        print("\n".join(failures))
    print(f"\n{'PASS' if not failed and not failures else 'FAIL'} in {runtime:.1f}s")
    print(f"artifacts: {ART}")
    return 0 if (not failed and not failures) else 1


if __name__ == "__main__":
    sys.exit(main())


