"""Verify plot_quick dimension-aware fix for 2D models (BUG-3)."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "live"))
from harness import LiveSession
from comsol_mcp.core import plotting

MODEL = ROOT / "comsol_workspace" / "demo_heat2d.mph"


def main():
    failures = []
    with LiveSession("plot2d_fix", create_model=False) as live:
        model = live.client.load(str(MODEL))
        print("loaded:", model.name(), "sdim:", plotting.model_space_dim(model))
        out = plotting.plot_quick(model, "T", plot_type="surface", width=500, height=400,
                                  title="2D heat surface")
        print("plot_quick surface ->", {k: out.get(k) for k in ("plotgroup", "feature", "plot_type", "path", "size", "valid")})
        groups = plotting.list_plot_groups(model)
        types = {g["tag"]: g.get("type") for g in groups}
        print("plot groups:", types)
        if types.get(out["plotgroup"]) != "PlotGroup2D":
            failures.append(f"expected PlotGroup2D, got {types.get(out['plotgroup'])}")
        if not out.get("valid"):
            failures.append("image not valid")

        # contour on 2D -> PlotGroup2D Contour
        out2 = plotting.plot_quick(model, "T", plot_type="contour", width=400, height=300)
        print("plot_quick contour ->", {k: out2.get(k) for k in ("plotgroup", "feature", "plot_type", "valid")})
        if out2.get("plot_type") != "contour2d":
            failures.append(f"contour not remapped: {out2.get('plot_type')}")

        # explicit streamline2d feature creation on a 2D group with a heat flux vector
        try:
            pg = plotting.create_plot_group(model, "PlotGroup2D", tag="pg_flow")
            plotting.add_plot_feature(model, "pg_flow", "Contour", expression="T")
            plotting.run_plot(model, "pg_flow")
            print("manual 2D contour group OK")
        except Exception as exc:
            failures.append(f"manual 2D group failed: {exc}")
    print("\nRESULT:", "PASS" if not failures else f"FAIL {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
