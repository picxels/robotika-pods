"""
Robotika Lab Console — Universal Dynamic Pod Server.
Serves one unified, beginner-friendly Robotika Darkroom UI driven by a tiny
per-issue cartridge manifest.json (supports both Python runners & headless ComfyUI).
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import threading
import time
import traceback
import uuid
import zipfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from comfy_adapter import run_comfy

CONSOLE_DIR = Path(__file__).resolve().parent
PODS_ROOT = CONSOLE_DIR.parent
STATIC_DIR = CONSOLE_DIR / "static"

CARTRIDGE_NAME = os.environ.get("ROBOTIKA_CARTRIDGE", "molmo-3-3d-vision").strip()
CARTRIDGE_DIR = PODS_ROOT / "cartridges" / CARTRIDGE_NAME
BOOT_STATUS_FILE = Path(os.environ.get("ROBOTIKA_BOOT_STATUS", "/tmp/robotika_boot.json"))
BOOT_LOG_FILE = Path(os.environ.get("ROBOTIKA_BOOT_LOG", "/tmp/robotika_boot.log"))
MOCK_MODE = os.environ.get("ROBOTIKA_MOCK", "0") in ("1", "true", "yes")

DEFAULT_OUT_DIR = Path("/workspace/robotika-outputs") if Path("/workspace").exists() else (PODS_ROOT / ".local-outputs")
OUT_DIR = Path(os.environ.get("ROBOTIKA_OUT_DIR", str(DEFAULT_OUT_DIR)))
UPLOAD_DIR = OUT_DIR / "_uploads"
OUT_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Robotika Lab Console", docs_url=None, redoc_url=None)

JOBS: dict[str, dict[str, Any]] = {}
HISTORY: list[dict[str, Any]] = []
RUNNER_LOCK = threading.Lock()
LOADED_RUNNER: Any = None


def load_manifest() -> dict[str, Any]:
    manifest_path = CARTRIDGE_DIR / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Cartridge manifest missing: {manifest_path}")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def get_gpu_info() -> dict[str, Any]:
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        ).strip()
        if out:
            first = out.splitlines()[0].split(",")
            name = first[0].strip().replace("NVIDIA ", "").replace("GeForce ", "")
            used_gb = round(float(first[1].strip()) / 1024.0, 1)
            total_gb = round(float(first[2].strip()) / 1024.0, 1)
            return {"name": name, "vram_used_gb": used_gb, "vram_total_gb": total_gb}
    except Exception:
        pass
    return {"name": "Preview Mode" if MOCK_MODE else "GPU Pod", "vram_used_gb": None, "vram_total_gb": None}


def read_boot_status() -> dict[str, Any]:
    if MOCK_MODE:
        return {
            "state": "ready",
            "percent": 100,
            "step": 3,
            "total_steps": 3,
            "message": "Preview mode ready (simulated outputs)",
            "eta": "Ready",
        }
    if BOOT_STATUS_FILE.exists():
        try:
            data = json.loads(BOOT_STATUS_FILE.read_text(encoding="utf-8"))
            if BOOT_LOG_FILE.exists():
                tail = BOOT_LOG_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()[-25:]
                data["log_tail"] = "\n".join(tail)
            return data
        except Exception:
            pass
    return {
        "state": "ready",
        "percent": 100,
        "step": 3,
        "total_steps": 3,
        "message": "Studio ready",
        "eta": "Ready",
    }


def _load_python_runner(manifest: dict[str, Any]) -> Any:
    global LOADED_RUNNER
    if LOADED_RUNNER is not None:
        return LOADED_RUNNER
    entry = manifest.get("backend", {}).get("entrypoint", "runner.py")
    runner_path = CARTRIDGE_DIR / entry
    if not runner_path.exists():
        raise FileNotFoundError(f"Runner script missing: {runner_path}")
    spec = importlib.util.spec_from_file_location("robotika_cartridge_runner", str(runner_path))
    if not spec or not spec.loader:
        raise RuntimeError(f"Could not load runner module from {runner_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    LOADED_RUNNER = mod
    return mod


def _resolve_sample_path(sample_ref: str, manifest: dict[str, Any] | None = None) -> Path | None:
    if not sample_ref:
        return None
    name = Path(sample_ref).name
    samples_dir = CARTRIDGE_DIR / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    cand = (samples_dir / name).resolve()
    try:
        cand.relative_to(samples_dir.resolve())
    except ValueError:
        return None
    if cand.exists():
        return cand
    # Auto-fetch bundled public sample URL on demand if setup.sh hasn't cached it yet
    m = manifest or load_manifest()
    url = (m.get("sampleUrls") or {}).get(name)
    if url and isinstance(url, str) and url.startswith("https://"):
        try:
            import httpx
            r = httpx.get(url, follow_redirects=True, timeout=15.0)
            if r.status_code == 200 and r.content:
                cand.write_bytes(r.content)
                return cand
        except Exception:
            return None
    return None


def _run_mock(manifest: dict[str, Any], inputs: dict[str, Any], out_dir: Path, progress_cb) -> dict[str, Any]:
    """Deterministic visual smoke-test mode for local UI verification without GPU weights."""
    from PIL import Image, ImageDraw

    progress_cb(25, "Mock mode: preparing input image...")
    time.sleep(0.35)
    progress_cb(68, "Mock mode: rendering Robotika verification overlay...")
    time.sleep(0.35)

    img_path = None
    for key in ("image", "photo", "portrait"):
        val = inputs.get(key)
        if val and Path(str(val)).exists():
            img_path = Path(str(val))
            break

    if img_path:
        im = Image.open(img_path).convert("RGB")
    else:
        im = Image.new("RGB", (960, 600), (20, 22, 26))
        d0 = ImageDraw.Draw(im)
        for gx in range(0, 960, 48):
            d0.line([(gx, 0), (gx, 600)], fill=(38, 30, 32), width=1)
        for gy in range(0, 600, 48):
            d0.line([(0, gy), (960, gy)], fill=(38, 30, 32), width=1)
        d0.rectangle([160, 160, 480, 430], fill=(42, 46, 54), outline=(90, 96, 108), width=2)
        d0.rectangle([570, 220, 710, 450], fill=(48, 52, 62), outline=(90, 96, 108), width=2)

    orig_name = f"mock_orig_{int(time.time() * 1000)}.png"
    im.save(out_dir / orig_name)

    w, h = im.size
    draw = ImageDraw.Draw(im)
    mode = str(inputs.get("mode", "box3d"))
    target = str(inputs.get("target", "object"))

    # Draw crisp vermilion mockup geometry matching mode
    x1, y1, x2, y2 = int(w * 0.18), int(h * 0.28), int(w * 0.52), int(h * 0.72)
    dx, dy = int(w * 0.045), -int(h * 0.05)
    if mode == "box3d":
        draw.rectangle([x1, y1, x2, y2], outline=(214, 35, 40), width=4)
        draw.rectangle([x1 + dx, y1 + dy, x2 + dx, y2 + dy], outline=(245, 110, 114), width=2)
        for px, py in [(x1, y1), (x2, y1), (x1, y2), (x2, y2)]:
            draw.line([(px, py), (px + dx, py + dy)], fill=(214, 35, 40), width=3)
        tag = f"MOCK 3D BOX · {target} · 4.20 m"
    elif mode == "segment":
        overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        od.rounded_rectangle([x1, y1, x2, y2], radius=24, fill=(214, 35, 40, 95), outline=(214, 35, 40, 255), width=4)
        im = Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(im)
        tag = f"MOCK MASK · {target}"
    else:
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        draw.ellipse([cx - 22, cy - 22, cx + 22, cy + 22], outline=(214, 35, 40), width=4)
        draw.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=(255, 255, 255))
        tag = f"MOCK {mode.upper()} · {target}"

    draw.rectangle([x1, max(4, y1 - 28), min(w - 4, x1 + 320), y1], fill=(214, 35, 40))
    draw.text((x1 + 8, max(8, y1 - 22)), tag, fill=(255, 255, 255))

    out_name = f"mock_out_{int(time.time() * 1000)}.png"
    im.save(out_dir / out_name)
    progress_cb(100, "Complete (Mock Preview)")

    return {
        "media_type": manifest.get("output", {}).get("type", "vision_overlay"),
        "media_file": out_name,
        "compare_file": orig_name,
        "summary": f"Preview run for '{target}' ({mode}) — real GPU pod executes allenai/Molmo3-4B.",
        "metrics": f"0.7s · {w}×{h} · MOCK",
        "raw_text": f"<mock mode='{mode}'>{target}</mock>",
        "json_data": {
            "mock": True,
            "mode": mode,
            "target": target,
            "detections": [{"label": target, "center_px": [w // 2, h // 2], "depth_m": 4.2}],
        },
    }


def _execute_job(job_id: str, manifest: dict[str, Any], inputs: dict[str, Any]) -> None:
    job = JOBS[job_id]
    t0 = time.monotonic()

    def progress_cb(pct: int, msg: str) -> None:
        job["progress"] = max(0, min(100, int(pct)))
        job["message"] = str(msg)

    try:
        job["status"] = "running"
        progress_cb(5, "Starting run...")
        with RUNNER_LOCK:
            if MOCK_MODE:
                result = _run_mock(manifest, inputs, OUT_DIR, progress_cb)
            elif manifest.get("backend", {}).get("type") == "comfyui":
                result = run_comfy(manifest, CARTRIDGE_DIR, inputs, OUT_DIR, progress_cb)
            else:
                mod = _load_python_runner(manifest)
                result = mod.run(inputs=inputs, out_dir=OUT_DIR, progress_cb=progress_cb, cartridge_dir=CARTRIDGE_DIR)

        elapsed = round(time.monotonic() - t0, 2)
        media_file = result.get("media_file")
        compare_file = result.get("compare_file")
        gallery_files = result.get("gallery_files") or ([media_file] if media_file else [])

        payload = {
            "job_id": job_id,
            "elapsed_s": elapsed,
            "media_type": result.get("media_type", manifest.get("output", {}).get("type", "image")),
            "media_url": f"api/outputs/{media_file}" if media_file else None,
            "compare_url": f"api/outputs/{compare_file}" if compare_file else None,
            "gallery_urls": [f"api/outputs/{f}" for f in gallery_files if f],
            "summary": result.get("summary", "Run completed."),
            "metrics": result.get("metrics", f"{elapsed}s"),
            "raw_text": result.get("raw_text", ""),
            "tip": result.get("tip", ""),
            "json_data": result.get("json_data"),
            "label": result.get("label") or f"Run #{len(HISTORY) + 1}",
        }
        job["status"] = "done"
        job["progress"] = 100
        job["message"] = "Complete"
        job["result"] = payload

        HISTORY.insert(0, payload)
        if len(HISTORY) > 12:
            HISTORY.pop()
    except Exception as exc:
        job["status"] = "error"
        job["error"] = str(exc)
        job["traceback"] = traceback.format_exc(limit=4)
        job["message"] = f"Error: {exc}"


@app.get("/api/status")
def api_status():
    boot = read_boot_status()
    gpu = get_gpu_info()
    return {
        "boot": boot,
        "gpu": gpu,
        "cartridge": CARTRIDGE_NAME,
        "mock": MOCK_MODE,
    }


@app.get("/api/manifest")
def api_manifest():
    try:
        manifest = load_manifest()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    # Expose available sample assets cleanly (disk + declared sampleUrls)
    samples_dir = CARTRIDGE_DIR / "samples"
    seen: set[str] = set()
    available_samples = []
    if samples_dir.exists():
        for p in sorted(samples_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".wav", ".mp3", ".mp4"):
                seen.add(p.name)
                available_samples.append({"name": p.name, "url": f"api/samples/{p.name}"})
    for name in sorted((manifest.get("sampleUrls") or {}).keys()):
        if name not in seen:
            available_samples.append({"name": name, "url": f"api/samples/{name}"})
    manifest["availableSamples"] = available_samples
    return manifest


@app.get("/api/samples/{filename}")
def api_sample(filename: str):
    path = _resolve_sample_path(filename)
    if not path:
        raise HTTPException(status_code=404, detail="Sample not found")
    return FileResponse(path)


@app.post("/api/run")
async def api_run(
    values: str = Form("{}"),
    files: list[UploadFile] = File(default=[]),
    file_keys: list[str] = Form(default=[]),
):
    boot = read_boot_status()
    if boot.get("state") not in ("ready", None):
        raise HTTPException(status_code=503, detail="Pod is still downloading weights. Please wait until setup finishes.")

    manifest = load_manifest()
    try:
        parsed_values = json.loads(values)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON in 'values' field.")

    # Save uploaded files and resolve any preset sample filenames
    for idx, up in enumerate(files):
        key = file_keys[idx] if idx < len(file_keys) else "image"
        ext = Path(up.filename or "upload.bin").suffix or ".bin"
        dest = UPLOAD_DIR / f"{uuid.uuid4().hex}{ext}"
        data = await up.read()
        dest.write_bytes(data)
        parsed_values[key] = str(dest)

    for ctrl in manifest.get("controls", []):
        if ctrl.get("type") in ("file_image", "file_audio", "file_video"):
            cid = ctrl["id"]
            val = parsed_values.get(cid)
            if isinstance(val, str) and val and not Path(val).exists():
                sample = _resolve_sample_path(val)
                if sample:
                    parsed_values[cid] = str(sample)

    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "progress": 0,
        "message": "Queued...",
        "result": None,
        "error": None,
    }
    t = threading.Thread(target=_execute_job, args=(job_id, manifest, parsed_values), daemon=True)
    t.start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def api_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/history")
def api_history():
    return {"runs": HISTORY}


@app.get("/api/outputs/{filename}")
def api_output_file(filename: str):
    safe = (OUT_DIR / Path(filename).name).resolve()
    try:
        safe.relative_to(OUT_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=403, detail="Invalid path")
    if not safe.exists():
        raise HTTPException(status_code=404, detail="Output file not found")
    return FileResponse(safe)


@app.get("/api/outputs.zip")
def api_outputs_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(OUT_DIR.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)
    buf.seek(0)
    headers = {"Content-Disposition": f'attachment; filename="robotika-{CARTRIDGE_NAME}-outputs.zip"'}
    return StreamingResponse(buf, media_type="application/zip", headers=headers)


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
