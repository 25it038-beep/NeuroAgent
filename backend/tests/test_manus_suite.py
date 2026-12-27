import asyncio
import io
import shutil
import uuid
import zipfile

import pandas as pd
from openpyxl import load_workbook
from PIL import Image

from app.ai_provider import NvidiaAIProvider, select_auto_model
from app.doc_generators import build_creative_svg_and_png, build_rich_xlsx
from app.docker_sandbox import run_in_docker_sandbox


def test_d_pandas_dataset_analysis_to_xlsx():
    """TEST D: Analyze real CSV dataset with pandas and produce XLSX with formulas & chart."""
    csv_data = "category,planned,actual\nCompute,1200,950\nStorage,400,320\nBandwidth,250,180\n"
    df = pd.read_csv(io.StringIO(csv_data))
    assert len(df) == 3
    assert int(df["planned"].sum()) == 1850
    rows = df[["category", "planned", "actual"]].values.tolist()
    xlsx_bytes = build_rich_xlsx("Dataset Analysis", rows, [["T-1", "Analyze CSV", "NEURO", "Completed", 1]])
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert str(wb["Project Budget"]["B5"].value).startswith("=SUM(")
    assert len(wb["Project Budget"]._charts) == 1


def test_g_creative_svg_png_and_zip():
    """TEST G: Generate original SVG + PNG visual assets and package into validated ZIP."""
    svg, png = build_creative_svg_and_png("NEURO AI", "Think. Execute. Deliver.")
    assert svg.startswith(b"<svg")
    assert png.startswith(b"\x89PNG")
    img = Image.open(io.BytesIO(png))
    assert img.size == (800, 450)

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("brand.svg", svg)
        zf.writestr("brand.png", png)
    with zipfile.ZipFile(io.BytesIO(zbuf.getvalue()), "r") as zf:
        assert zf.testzip() is None
        assert set(zf.namelist()) == {"brand.svg", "brand.png"}


def test_j_autonomous_error_detection_and_recovery():
    """TEST J: Introduce real Python bug -> run in Docker sandbox -> AI fixes from stderr -> rerun passes."""
    uid = "rec-" + uuid.uuid4().hex[:6]
    pid = "p-" + uuid.uuid4().hex[:6]
    buggy_code = "def add(a, b):\n    return a + b\nprint(add(20, '22'))\n"
    try:
        from app.security import safe_resolve_workspace_path
        p = safe_resolve_workspace_path(uid, pid, "calc.py")
        p.write_text(buggy_code)

        # 1. Run buggy script -> must fail with TypeError
        r1 = asyncio.run(run_in_docker_sandbox(uid, pid, "python3 calc.py"))
        assert r1["returncode"] != 0
        assert "TypeError" in r1["stderr"]

        # 2. AI inspects stderr and repairs code
        ai = NvidiaAIProvider()
        model = select_auto_model("build", "fix python TypeError")
        fix_resp = asyncio.run(
            ai.complete(
                [{
                    "role": "user",
                    "content": (
                        "Fix this Python TypeError so it prints 42 cleanly. "
                        "Return ONLY valid Python code with no markdown fences.\n\n"
                        f"Error:\n{r1['stderr']}\n\nCode:\n{buggy_code}"
                    ),
                }],
                model=model,
                max_tokens=1024,
            )
        )
        fixed = fix_resp.content.strip()
        if fixed.startswith("```"):
            fixed = "\n".join(fixed.splitlines()[1:])
            if fixed.endswith("```"):
                fixed = fixed[:-3].strip()
        p.write_text(fixed)

        # 3. Rerun in Docker sandbox -> must pass and output 42
        r2 = asyncio.run(run_in_docker_sandbox(uid, pid, "python3 calc.py"))
        assert r2["returncode"] == 0, f"Fixed code still failed: {r2['stderr']}"
        assert "42" in r2["stdout"]
    finally:
        shutil.rmtree(f"/data/workspace/neuro/workspaces/{uid}", ignore_errors=True)
