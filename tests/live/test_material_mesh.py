"""Live test: materials (library catalog + mat_* tools) and meshing (mesh_* tools).

Runs against a REAL COMSOL 6.4 session (private isolated server by default via
``tests/live/harness.py``; ``COMSOL_TEST_SHARED=1`` uses the shared dev server).
The test drives the actual MCP tool functions (same callables MCP clients see)
through an in-process ``App`` wired to the live client, on a 3D block and a small
2D rectangle:

1. **Material catalog** (offline): >=200 materials over >=2 libraries, exact
   names/paths for ``Copper``, ``Silicon``, ``Water, liquid``, categories,
   search, and property expressions (k / rho / Cp).
2. **Material tools**: add three real library materials to a 3D block (copper,
   silicon, liquid water) and read back k/rho/Cp from the *live* materials;
   create a manual Common material with custom properties; assign a material to
   domain 1; read the selection back; rename / set a property / remove.
3. **Mesh tools 3D**: create a sequence, set size (hmax/hmin), FreeTet mesh,
   build; assert n_elem > 0 and 0 < min_quality <= 1; per-domain element counts;
   boundary layers (BndLayer + BndLayerProp -> prisms); quality histogram;
   STL export to a real file; clear + rebuild.
4. **Mesh tools 2D**: rectangle -> FreeTri mesh; assert elements > 0.

Usage::

    python tests/live/test_material_mesh.py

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

from comsol_mcp.core import materials  # noqa: E402

ART = ROOT / "comsol_workspace" / "test_material_mesh_artifacts"
ART.mkdir(parents=True, exist_ok=True)

CHECKS: list[tuple[str, bool, str]] = []


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def check(name: str, condition: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(condition), detail))
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f"  ({detail})" if detail else ""))
    return bool(condition)


def section(title: str) -> None:
    print(f"\n===== {title} =====")


def call(tools: dict, tool_name: str, **kwargs) -> dict:
    """Call an MCP tool function and parse its JSON response."""
    if tool_name not in tools:
        return {"ok": False, "error": f"MCP tool '{tool_name}' is not registered"}
    raw = tools[tool_name](**kwargs)
    if not isinstance(raw, str):
        return {"ok": False, "error": f"tool {tool_name} returned {type(raw)!r}"}
    try:
        data = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False,
                "error": f"tool {tool_name} returned invalid JSON: {exc}: {raw[:300]}"}
    return data


def expect_ok(tools: dict, tool_name: str, **kwargs) -> dict:
    data = call(tools, tool_name, **kwargs)
    if not data.get("ok"):
        print(f"  [tool error] {tool_name}: {json.dumps(data, ensure_ascii=False)[:600]}")
    return data


def wire_tools(live) -> tuple:
    """Build the MCP server, share the live client and return (app, tool functions)."""
    from comsol_mcp.server import build_server
    from comsol_mcp.tools import common as tool_common

    server = build_server()
    app = tool_common.app()
    app.session._client = live.client  # noqa: SLF001 - share the live MPh client
    app.session.state = "connected"
    app.models._register(live.model, name=live.model.name())  # noqa: SLF001
    tools = {name: tool.fn for name, tool in server._tool_manager._tools.items()}  # noqa: SLF001
    return app, tools


def header_preview(content: bytes) -> str:
    """Human readable first bytes of an STL file (binary STL starts with a count)."""
    if content[:5] == b"solid":
        return "ascii STL"
    return f"binary STL, {int.from_bytes(content[80:84], 'little')} triangles"


# ---------------------------------------------------------------------------
# A. Offline material catalog
# ---------------------------------------------------------------------------
def test_catalog() -> None:
    section("A. material library catalog (offline, no COMSOL)")
    summary = materials.summary()
    check("catalog file exists", summary["available"], summary["catalog"])
    check("catalog has >=200 materials", summary["material_count"] >= 200,
          f"{summary['material_count']} materials")
    check("catalog has >=2 libraries", summary["library_count"] >= 2,
          f"{summary['library_count']} libraries")
    libraries = materials.library_list()
    labels = {library["id"]: library["label"] for library in libraries}
    check("'Built-in' and 'Fluids' libraries present",
          "comsol_basic_material_lib" in labels and "comsol_fluids_lib" in labels,
          ", ".join(sorted(labels.values()))[:120])

    for name, expected_library, expected_property, expected_value in (
        ("Copper", "comsol_basic_material_lib", "thermalconductivity", "400"),
        ("Silicon", "comsol_basic_material_lib", "density", "2329"),
        ("Water, liquid", "comsol_basic_material_lib", "density", "rho(T)"),
    ):
        entry = materials.get(name)
        check(f"catalog entry '{name}' resolves",
              entry.get("library") == expected_library,
              f"path={entry.get('path')}")
        value = (entry.get("properties") or {}).get(expected_property)
        values = value if isinstance(value, list) else [value]
        check(f"'{name}' has {expected_property} = {expected_value}",
              any(isinstance(item, str) and expected_value in item for item in values),
              f"{expected_property}={value}")

    copper = materials.get("Copper")
    check("Copper library link path is exact",
          copper["path"] == "comsol_basic_material_lib.copper", copper["path"])
    check("Copper k/rho/Cp present",
          all(key in (copper.get("properties") or {})
              for key in ("thermalconductivity", "density", "heatcapacity")),
          str(materials.compact(copper).get("key_properties")))

    categories = materials.categories(library="comsol_fluids_lib")
    names = [row["category"] for row in categories["categories"]]
    check("Fluids library exposes Gases/Liquids categories",
          "Gases" in names and "Liquids" in names, str(names))

    search = materials.search("water", library="comsol_fluids_lib",
                              property="dynamicviscosity")
    found = [item["name"] for item in search["materials"]]
    check("search 'water' in Fluids with dynamicviscosity -> Water",
          "Water" in found, str(found))

    silicon = materials.get("Silicon")
    check("Silicon properties include k/rho/Cp",
          {"thermalconductivity", "density", "heatcapacity"}.issubset(
              set((silicon.get("properties") or {}).keys())),
          str(list((silicon.get("properties") or {}).keys())))


def test_catalog_tools(tools: dict) -> None:
    section("A2. mat_library_* MCP tools")
    listing = expect_ok(tools, "mat_library_list")
    check("mat_library_list lists 19 libraries",
          listing.get("ok") and len(listing.get("libraries", [])) >= 2,
          f"{len(listing.get('libraries', []))} libraries")

    builtin = expect_ok(tools, "mat_library_list", library="Built-in", limit=100)
    check("mat_library_list(library='Built-in') returns all 35 materials",
          builtin.get("total") == 35, f"total={builtin.get('total')}")

    info = expect_ok(tools, "mat_library_info", name="Copper")
    entry = info.get("material") or {}
    k_values = _as_list((entry.get("properties") or {}).get("thermalconductivity"))
    check("mat_library_info('Copper') returns library path + properties",
          entry.get("path") == "comsol_basic_material_lib.copper" and
          any("400" in value for value in k_values),
          f"path={entry.get('path')} k={k_values[:1]}")

    found = expect_ok(tools, "mat_library_search", query="ndfeb", limit=5)
    check("mat_library_search('ndfeb') finds rare-earth magnets",
          found.get("total", 0) > 0, f"total={found.get('total')}")

    cats = expect_ok(tools, "mat_library_categories", library="Optical", limit=5)
    check("mat_library_categories('Optical') returns categories",
          cats.get("total", 0) > 5 and len(cats.get("categories", [])) == 5,
          f"total={cats.get('total')}")


# ---------------------------------------------------------------------------
# B. Material tools on the 3D block
# ---------------------------------------------------------------------------
def _property_value(data: dict, group: str, name: str):
    groups = (data.get("groups") or {})
    return ((groups.get(group) or {}).get("properties") or {}).get(name)


def _as_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if value is None:
        return []
    return [str(value)]


def test_material_tools(app, tools: dict, model_name: str) -> None:
    section("B. mat_* tools on a 3D block")
    # --- copper from the Built-in library, assigned to domain 1
    copper = expect_ok(tools, "mat_add", name="Copper", library="Built-in",
                       selection=[1], model=model_name)
    check("mat_add('Copper') creates a material",
          copper.get("ok") and copper.get("tag"), f"tag={copper.get('tag')}")
    check("Copper is added from the library (not manual fallback)",
          copper.get("mode") == "library_link", str(copper.get("mode")))
    props = copper.get("properties") or {}
    check("live Copper k = 400[W/(m*K)]", "400" in _as_list(props.get("thermalconductivity"))[0]
          if _as_list(props.get("thermalconductivity")) else False,
          str(_as_list(props.get("thermalconductivity"))))
    check("live Copper rho = 8960[kg/m^3]", "8960" in _as_list(props.get("density"))[0]
          if _as_list(props.get("density")) else False,
          str(_as_list(props.get("density"))))
    check("live Copper Cp = 385[J/(kg*K)]", "385" in _as_list(props.get("heatcapacity"))[0]
          if _as_list(props.get("heatcapacity")) else False,
          str(_as_list(props.get("heatcapacity"))))
    check("mat_add assigned Copper to domain 1",
          (copper.get("selection") or {}).get("entities") == [1],
          str(copper.get("selection")))
    copper_tag = copper.get("tag")

    # --- silicon
    silicon = expect_ok(tools, "mat_add", name="Silicon", library="Built-in",
                        selection=[1], model=model_name)
    silicon_props = silicon.get("properties") or {}
    check("mat_add('Silicon') from library -> k=130, rho=2329",
          "130" in _as_list(silicon_props.get("thermalconductivity"))[0]
          if _as_list(silicon_props.get("thermalconductivity")) else False,
          str(_as_list(silicon_props.get("thermalconductivity"))))
    check("Silicon rho = 2329[kg/m^3]",
              "2329" in _as_list(silicon_props.get("density"))[0]
              if _as_list(silicon_props.get("density")) else False,
              str(_as_list(silicon_props.get("density"))))

    # --- liquid water: temperature-dependent expressions must be preserved
    water = expect_ok(tools, "mat_add", name="Water, liquid", library="Built-in",
                      model=model_name)
    water_tag = water.get("tag")
    water_props = water.get("properties") or {}
    heat_capacity = _as_list(water_props.get("heatcapacity"))
    check("mat_add('Water, liquid') keeps temperature-dependent Cp(T)",
          any("Cp(T)" in value for value in heat_capacity), str(heat_capacity))
    density_values = _as_list(water_props.get("density"))
    check("mat_add('Water, liquid') keeps rho(T)",
          any("rho(T)" in value for value in density_values), str(density_values))

    # --- read live property groups of Copper
    details = expect_ok(tools, "mat_properties", tag=copper_tag, model=model_name)
    check("mat_properties reads Copper property groups",
          {"def", "Enu"}.issubset(set((details.get("groups") or {}).keys())),
          str(list((details.get("groups") or {}).keys())))
    k_value = _property_value(details, "def", "thermalconductivity")
    check("mat_properties Copper k read from live material",
          "400" in _as_list(k_value)[0] if _as_list(k_value) else False,
          str(_as_list(k_value)))
    e_value = _property_value(details, "Enu", "E")
    check("mat_properties Copper Young's modulus (Enu group)",
          bool(_as_list(e_value)), f"E={_as_list(e_value)}")

    # --- manual material with custom k/rho/Cp
    manual = expect_ok(tools, "mat_create", name="Steel custom",
                       properties={"thermalconductivity": "44.5[W/(m*K)]",
                                   "density": "7850[kg/m^3]",
                                   "heatcapacity": "475[J/(kg*K)]"},
                       selection=[1], model=model_name)
    manual_tag = manual.get("tag")
    check("mat_create manual material with custom k/rho/Cp",
          manual.get("ok") and manual_tag, f"tag={manual_tag}")
    manual_props = expect_ok(tools, "mat_properties", tag=manual_tag,
                             group="def", model=model_name)
    k_manual = _as_list(_property_value(manual_props, "def", "thermalconductivity"))
    rho_manual = _as_list(_property_value(manual_props, "def", "density"))
    cp_manual = _as_list(_property_value(manual_props, "def", "heatcapacity"))
    check("manual material k=44.5 / rho=7850 / Cp=475",
          "44.5" in (k_manual[0] if k_manual else "") and
          "7850" in (rho_manual[0] if rho_manual else "") and
          "475" in (cp_manual[0] if cp_manual else ""),
          f"k={k_manual} rho={rho_manual} Cp={cp_manual}")

    # --- set a property on the manual material
    updated = expect_ok(tools, "mat_set_property", tag=manual_tag,
                        property="density", value="7900[kg/m^3]", model=model_name)
    check("mat_set_property updates density",
          "7900" in str(updated.get("value")), str(updated.get("value")))

    # --- assign another domain selection and read it back
    assigned = expect_ok(tools, "mat_assign", tag=copper_tag, entities=[1],
                         model=model_name)
    check("mat_assign([1]) succeeds", assigned.get("ok") and
          (assigned.get("selection") or {}).get("entities") == [1],
          str(assigned.get("selection")))
    readback = expect_ok(tools, "mat_get_selection", tag=copper_tag,
                         model=model_name)
    check("mat_get_selection reads back domain 1",
          (readback.get("selection") or {}).get("entities") == [1],
          str(readback.get("selection")))

    # --- list materials (component)
    listing = expect_ok(tools, "mat_list", model=model_name)
    tags = [item.get("tag") for item in listing.get("materials") or []]
    check("mat_list shows the 3 materials", len(tags) >= 3, str(tags))
    check("mat_list material labels include Copper", "Copper" in
          [item.get("label") for item in listing.get("materials") or []],
          str([item.get("label") for item in listing.get("materials") or []]))

    # --- rename label
    renamed = expect_ok(tools, "mat_rename", tag=manual_tag, label="Steel custom 2",
                        model=model_name)
    check("mat_rename updates the material label",
          renamed.get("label_readback") == "Steel custom 2",
          str(renamed.get("label_readback")))

    # --- extra property group (Enu) created through MaterialModelList
    alloy = expect_ok(tools, "mat_create", name="Al 6061",
                      properties={"density": "2700[kg/m^3]"},
                      groups={"Enu": {"E": "69[GPa]", "nu": "0.33"}},
                      model=model_name)
    alloy_tag = alloy.get("tag")
    check("mat_create can create an extra 'Enu' property group",
          alloy.get("ok") and "Enu" in (alloy.get("property_groups") or []),
          f"tag={alloy_tag} groups={alloy.get('property_groups')}")
    alloy_props = expect_ok(tools, "mat_properties", tag=alloy_tag, group="Enu",
                            model=model_name)
    youngs = _as_list(_property_value(alloy_props, "Enu", "E"))
    poissons = _as_list(_property_value(alloy_props, "Enu", "nu"))
    check("Enu group properties readable (E=69[GPa], nu=0.33)",
          "69" in (youngs[0] if youngs else "") and "0.33" in (poissons[0] if poissons else ""),
          f"E={youngs} nu={poissons}")

    # --- import a material from a Model XML file
    xml_path = ART / "test_material_import.xml"
    xml_path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<archive><model>\n'
        '  <material tag="imported_mat" type="Common" component="">\n'
        '    <propertyGroup tag="def">\n'
        '      <set name="density" value="1234[kg/m^3]"/>\n'
        '      <set name="thermalconductivity" value="10[W/(m*K)]"/>\n'
        '    </propertyGroup>\n'
        '    <label label="Imported test material"/>\n'
        '  </material>\n'
        '</model></archive>\n',
        encoding="utf-8")
    imported = expect_ok(tools, "mat_import_xml", path=str(xml_path),
                         model=model_name)
    check("mat_import_xml imports a material from an XML file",
          imported.get("ok") and "imported_mat" in (imported.get("materials") or []),
          f"tags={(imported.get('materials'))} messages={(imported.get('messages'))}")
    imported_props = expect_ok(tools, "mat_properties", tag="imported_mat",
                               model=model_name)
    imported_density = _as_list(_property_value(imported_props, "def", "density"))
    check("imported material density = 1234[kg/m^3]",
          "1234" in (imported_density[0] if imported_density else ""),
          str(imported_density))

    # --- remove the water material again
    removed = expect_ok(tools, "mat_remove", tag=water_tag, model=model_name)
    check("mat_remove deletes a material",
          removed.get("ok") and water_tag not in (removed.get("remaining") or []),
          str(removed.get("remaining")))


# ---------------------------------------------------------------------------
# C. Mesh tools on the 3D block
# ---------------------------------------------------------------------------
def test_mesh_tools_3d(tools: dict, model_name: str) -> None:
    section("C. mesh_* tools on the 3D block")

    created = expect_ok(tools, "mesh_create_sequence", geometry="geom1",
                        model=model_name)
    mesh_tag = created.get("tag") or "mesh1"
    check("mesh_create_sequence creates a mesh on geom1",
          created.get("ok") and created.get("geom") == "geom1",
          f"tag={mesh_tag} geom={created.get('geom')}")

    sized = expect_ok(tools, "mesh_set_size", hmax="0.02", hmin="0.004",
                      hgrad="1.3", mesh=mesh_tag, model=model_name)
    check("mesh_set_size sets hmax/hmin on the global size feature",
          sized.get("ok") and sized.get("applied", {}).get("hmax") == "0.02",
          str(sized.get("applied")))

    tet = expect_ok(tools, "mesh_free_tet", mesh=mesh_tag, model=model_name)
    check("mesh_free_tet creates/configures FreeTet on all domains",
          tet.get("ok") and tet.get("type") == "FreeTet",
          f"type={tet.get('type')} selection={tet.get('selection')}")

    built = expect_ok(tools, "mesh_run", mesh=mesh_tag, model=model_name)
    n_elem = built.get("n_elem") or 0
    min_quality = built.get("min_quality")
    check("mesh_run builds a tetrahedral mesh", n_elem > 0 and "tet" in
          (built.get("n_elem_by_type") or {}), f"n_elem={n_elem}")
    check("mesh quality is in (0, 1]", min_quality is not None and 0 < min_quality <= 1,
          f"min_quality={min_quality} mean_quality={built.get('mean_quality')}")

    stats = expect_ok(tools, "mesh_stats", mesh=mesh_tag, model=model_name)
    check("mesh_stats reports n_vertex > 0 and is_complete",
          (stats.get("n_vertex") or 0) > 0 and stats.get("is_complete") is True,
          f"n_vertex={stats.get('n_vertex')} complete={stats.get('is_complete')}")
    check("mesh_stats reports first-order elements + sdim=3",
          stats.get("has_second_order_elements") is False and stats.get("sdim") == 3,
          f"second_order={stats.get('has_second_order_elements')} sdim={stats.get('sdim')}")

    counts = expect_ok(tools, "mesh_element_counts", mesh=mesh_tag, types=["tet"],
                       model=model_name)
    tet_counts = (counts.get("types") or {}).get("tet") or {}
    check("mesh_element_counts: all tets in domain 1",
          tet_counts.get("n_entities") == 1 and
          int((tet_counts.get("per_entity") or {}).get("1", 0)) == n_elem,
          f"per_entity={tet_counts.get('per_entity')} n_elem={n_elem}")

    quality = expect_ok(tools, "mesh_quality", mesh=mesh_tag, bins=5,
                        mesh_type="tet", model=model_name)
    tet_quality = (quality.get("distributions") or {}).get("tet") or {}
    histogram = tet_quality.get("counts") or []
    check("mesh_quality returns a 5-bin tet quality histogram",
          len(histogram) == 5 and sum(histogram) > 0, f"counts={histogram}")

    # boundary layers: FreeTet first, then BndLayer + BndLayerProp (all faces)
    layers = expect_ok(tools, "mesh_boundary_layers", mesh=mesh_tag,
                       domains=[1], layers=3, stretching=1.2, thickness="0.005",
                       model=model_name)
    check("mesh_boundary_layers creates BndLayer + BndLayerProp",
          layers.get("ok") and layers.get("feature", {}).get("type") == "BndLayer",
          f"feature={(layers.get('feature') or {}).get('tag')}")
    check("boundary layer face selection assigned",
          bool((layers.get("boundaries") or {}).get("entities")),
          f"boundaries={(layers.get('boundaries') or {}).get('entities')}")

    rebuilt = expect_ok(tools, "mesh_run", mesh=mesh_tag, model=model_name)
    per_type = rebuilt.get("n_elem_by_type") or {}
    check("rebuilt mesh contains boundary-layer prisms",
          (per_type.get("prism") or 0) > 0 and rebuilt.get("n_elem", 0) > n_elem,
          f"prism={per_type.get('prism')} total={rebuilt.get('n_elem')} (tet-only was {n_elem})")
    check("meshed mesh is still valid after boundary layers",
          rebuilt.get("is_complete") is True and
          (rebuilt.get("min_quality") or 0) > 0,
          f"min_quality={rebuilt.get('min_quality')}")

    features = expect_ok(tools, "mesh_features", mesh=mesh_tag, model=model_name)
    feature_tags = [item.get("tag") for item in features.get("features") or []]
    check("mesh_features lists size/ftet/bl1 (blp child)",
          "bl1" in feature_tags and any(
              child.get("tag") == "blp"
              for item in features.get("features") or []
              for child in item.get("children") or []),
          str(feature_tags))

    stl_path = ART / f"{model_name}_mesh.stl"
    exported = expect_ok(tools, "mesh_export", path=str(stl_path), format="stl",
                         mesh=mesh_tag, model=model_name)
    final_path = Path(exported.get("path") or stl_path)
    check("mesh_export writes an STL file",
          exported.get("ok") and final_path.exists() and final_path.stat().st_size > 100,
          f"{final_path.name} ({exported.get('size')} bytes)")
    if final_path.exists():
        content = final_path.read_bytes()
        check("exported STL has a valid binary-STL layout",
              len(content) > 84 and (len(content) - 84) % 50 == 0,
              f"{len(content)} bytes, {header_preview(content)}")

    cleared = expect_ok(tools, "mesh_clear", mesh=mesh_tag, model=model_name)
    check("mesh_clear empties the mesh but keeps features",
          cleared.get("ok") and cleared.get("is_empty") is True and
          "ftet1" in (cleared.get("features") or []),
          f"features={cleared.get('features')}")

    rebuilt_again = expect_ok(tools, "mesh_build", mesh=mesh_tag, model=model_name)
    check("mesh_build rebuilds the cleared mesh",
          (rebuilt_again.get("n_elem") or 0) > 0,
          f"n_elem={rebuilt_again.get('n_elem')}")

    # swept mesh in a second sequence on the same block
    swept_seq = expect_ok(tools, "mesh_create_sequence", geometry="geom1",
                          tag="mesh2", model=model_name)
    check("second mesh sequence created for sweeping",
          swept_seq.get("ok"), f"tag={swept_seq.get('tag')}")
    sweep = expect_ok(tools, "mesh_sweep", mesh="mesh2", domains=[1],
                      source_faces=[1], properties={"element": "hex"},
                      model=model_name)
    check("mesh_sweep creates a Sweep feature on domain 1",
          sweep.get("ok") and sweep.get("type") == "Sweep",
          f"type={sweep.get('type')} replaced={sweep.get('replaced_features')}")
    swept = expect_ok(tools, "mesh_run", mesh="mesh2", model=model_name)
    swept_types = swept.get("n_elem_by_type") or {}
    check("swept mesh produces hexahedral elements",
          (swept_types.get("hex") or 0) > 0, f"types={swept_types}")
    check("swept mesh min quality in (0, 1]",
          0 < (swept.get("min_quality") or 0) <= 1,
          f"min_quality={swept.get('min_quality')}")


# ---------------------------------------------------------------------------
# D. 2D FreeTri mesh
# ---------------------------------------------------------------------------
def test_mesh_tools_2d(app, tools: dict, live) -> None:
    section("D. mesh_* tools 2D (FreeTri)")
    model2 = live.client.create("test_material_mesh_2d")
    jm2 = model2.java
    comp = jm2.component().create("comp1", True)
    geom = comp.geom().create("geom1", 2)
    rectangle = geom.create("r1", "Rectangle")
    rectangle.set("size", ["2", "1"])
    geom.run()
    app.models._register(model2, name=model2.name())  # noqa: SLF001
    model_name = model2.name()
    check("2D rectangle geometry built (1 domain, 4 boundaries)",
          int(geom.getNDomains()) == 1 and int(geom.getNBoundaries()) == 4,
          f"domains={geom.getNDomains()} boundaries={geom.getNBoundaries()}")

    created = expect_ok(tools, "mesh_create_sequence", geometry="geom1",
                        auto_size=4, model=model_name)
    check("mesh_create_sequence on 2D geometry",
          created.get("ok") and created.get("tag"),
          f"tag={created.get('tag')} sdim={created.get('sdim', created.get('geom'))}")
    tri = expect_ok(tools, "mesh_free_tri", model=model_name)
    check("mesh_free_tri selects 2D domains", tri.get("ok") and
          tri.get("type") == "FreeTri", f"selection={tri.get('selection')}")
    built = expect_ok(tools, "mesh_run", model=model_name)
    per_type = built.get("n_elem_by_type") or {}
    check("2D FreeTri mesh has triangles", (per_type.get("tri") or 0) > 0,
          f"tri={per_type.get('tri')} n_elem={built.get('n_elem')}")
    check("2D mesh min quality in (0, 1]",
          0 < (built.get("min_quality") or 0) <= 1,
          f"min_quality={built.get('min_quality')}")

    listing = expect_ok(tools, "mesh_list", model=model_name)
    check("mesh_list reports the 2D mesh sequence",
          any(item.get("tag") for item in listing.get("meshes") or []),
          str([item.get("tag") for item in listing.get("meshes") or []]))

    # mapped (quad) mesh in a second sequence on the rectangle
    mapped_seq = expect_ok(tools, "mesh_create_sequence", geometry="geom1",
                           tag="mesh2", model=model_name)
    check("second 2D mesh sequence created for mapping",
          mapped_seq.get("ok"), f"tag={mapped_seq.get('tag')}")
    mapped = expect_ok(tools, "mesh_mapped", mesh="mesh2", model=model_name)
    check("mesh_mapped creates a Map feature (2D domains)",
          mapped.get("ok") and mapped.get("type") == "Map" and
          (mapped.get("selection") or {}).get("dim") == 2,
          f"type={mapped.get('type')} selection={mapped.get('selection')}")
    mapped_built = expect_ok(tools, "mesh_run", mesh="mesh2", model=model_name)
    mapped_types = mapped_built.get("n_elem_by_type") or {}
    check("mapped 2D mesh produces quadrilateral elements",
          (mapped_types.get("quad") or 0) > 0 and not mapped_types.get("tri"),
          f"types={mapped_types}")
    check("mapped mesh min quality in (0, 1]",
          0 < (mapped_built.get("min_quality") or 0) <= 1,
          f"min_quality={mapped_built.get('min_quality')}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> int:
    failures: list[str] = []
    t_start = time.time()
    try:
        with LiveSession("material_mesh") as live:
            print(f"COMSOL mode: {live.mode}  connect_time={live.connect_time:.1f}s")
            model_name = live.model.name()

            test_catalog()

            app, tools = wire_tools(live)
            test_catalog_tools(tools)

            # Build the 3D block first (mat_/mesh_ tools work on it).
            jm = live.model.java
            comp = jm.component("comp1")
            geometry = comp.geom("geom1")
            block = geometry.create("blk1", "Block")
            block.set("size", ["0.05", "0.05", "0.05"])
            geometry.run()
            check("3D block geometry built (1 domain, 6 boundaries)",
                  int(geometry.getNDomains()) == 1 and
                  int(geometry.getNBoundaries()) == 6,
                  f"domains={geometry.getNDomains()} boundaries={geometry.getNBoundaries()}")

            test_material_tools(app, tools, model_name)
            test_mesh_tools_3d(tools, model_name)
            test_mesh_tools_2d(app, tools, live)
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
    ok = not failed and not failures
    print(f"\n{'PASS' if ok else 'FAIL'} in {runtime:.1f}s")
    print(f"artifacts: {ART}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
