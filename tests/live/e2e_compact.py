"""Check two-batch 3D conduction over stdio in a private COMSOL session."""
import asyncio
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from e2e_common import ROOT, field_value, server_env, parse_result


def step(tool, show=False, **args):
    return dict(tool=tool, args=args, show=show)


async def main():
    env = server_env(COMSOL_MCP_TOOL_PROFILE="compact", COMSOL_MCP_TOOL_DENY="java_eval",
                     COMSOL_MCP_AUTOSTART=1, COMSOL_MCP_CORES=2)
    params = StdioServerParameters(command=sys.executable, args=["-m", "comsol_mcp"],
                                   env=env, cwd=str(ROOT))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as client:
        await client.initialize()

        async def batch(*steps):
            data = parse_result(await client.call_tool("run_steps", {"steps": list(steps)}))
            assert data["ok"], data
            print("Completed", data["completed"], "steps", flush=True)
            return data["results"]

        try:
            faces = await batch(
                step("model_create", name="CompactHeat", dimension=3),
                step("geom_primitive", kind="Block", size=["0.1[m]", "0.05[m]", "0.02[m]"]),
                step("geom_build"),
                *(step("geom_entity_info", True, entity_dim=2, tol=1e-6,
                       filter_bbox=[None]*4+[z,z]) for z in (0, 0.02)))
            def face(index):
                items = faces[index]["entities"]
                assert len(items) == 1, items
                return items[0]["id"]
            bottom, top = face("4"), face("5")
            assert bottom != top
            result = await batch(
                step("mat_create", name="Steel", all_domains=True, properties={
                    "density": "8000[kg/m^3]", "thermalconductivity": "50[W/(m*K)]",
                    "heatcapacity": "500[J/(kg*K)]"}),
                step("phys_add", type="HeatTransfer", tag="ht"),
                step("phys_add_bc", interface="ht", bc="temperature", selection=[bottom],
                     properties={"T0": "293.15[K]"}),
                step("phys_add_bc", interface="ht", bc="heat_flux", selection=[top],
                     properties={"q0_input": "1e4[W/m^2]"}),
                step("mesh_create_sequence", auto_size=5), step("mesh_build"),
                step("study_stationary"),
                step("result_eval_point", expressions=["T"], coords=[[0.05, 0.025, 0.01]]))
            temp = field_value(result["8"])
            assert abs(temp - 295.15) < 0.02, result
            print("Midpoint temperature (K)", temp)
        finally:
            await batch(step("session_stop"))


if __name__ == "__main__":
    asyncio.run(main())
