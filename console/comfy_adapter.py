"""
Robotika Lab Console — Headless ComfyUI API Adapter.
Maps declarative manifest.json control bindings ({node, input}) onto a
workflow_api.json graph, uploads input files to ComfyUI, submits /prompt,
and polls /history until the target output node finishes.
"""
from __future__ import annotations

import copy
import json
import mimetypes
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import httpx


def _upload_to_comfy(client: httpx.Client, base_url: str, file_path: Path) -> str:
    mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    with file_path.open("rb") as fh:
        resp = client.post(
            f"{base_url}/upload/image",
            files={"image": (file_path.name, fh, mime)},
            data={"overwrite": "true"},
            timeout=60.0,
        )
    resp.raise_for_status()
    payload = resp.json()
    return payload.get("name", file_path.name)


def run_comfy(
    manifest: dict[str, Any],
    cartridge_dir: Path,
    inputs: dict[str, Any],
    out_dir: Path,
    progress_cb: Callable[[int, str], None],
) -> dict[str, Any]:
    backend = manifest.get("backend", {})
    comfy_port = int(backend.get("comfyPort", 8188))
    base_url = f"http://127.0.0.1:{comfy_port}"
    workflow_file = cartridge_dir / backend.get("workflow", "workflow_api.json")

    if not workflow_file.exists():
        raise FileNotFoundError(f"ComfyUI workflow not found: {workflow_file}")

    graph = copy.deepcopy(json.loads(workflow_file.read_text(encoding="utf-8")))
    client_id = uuid.uuid4().hex

    progress_cb(8, "Connecting to local ComfyUI engine...")
    with httpx.Client(timeout=120.0) as client:
        # Apply control bindings from manifest.json
        for ctrl in manifest.get("controls", []):
            bind = ctrl.get("bind")
            if not bind or not bind.get("node") or bind.get("node") == "ui_preview":
                continue
            cid = ctrl["id"]
            if cid not in inputs or inputs[cid] is None:
                continue

            val = inputs[cid]
            node_id = str(bind["node"])
            field = str(bind["input"])
            if node_id not in graph:
                continue

            if ctrl.get("type") in ("file_image", "file_audio", "file_video"):
                p = Path(str(val))
                if p.exists():
                    val = _upload_to_comfy(client, base_url, p)

            # Optional value transform for compound bindings (e.g. square width/height)
            if bind.get("splitSquare"):
                sz = int(val)
                graph[node_id]["inputs"]["width"] = sz
                graph[node_id]["inputs"]["height"] = sz
            elif bind.get("boolMap") and str(val) in bind["boolMap"]:
                for k, v in bind["boolMap"][str(val)].items():
                    graph[node_id]["inputs"][k] = v
            else:
                graph[node_id]["inputs"][field] = val

        progress_cb(18, "Queueing workflow on GPU...")
        res = client.post(
            f"{base_url}/prompt",
            json={"prompt": graph, "client_id": client_id},
            timeout=30.0,
        )
        res.raise_for_status()
        prompt_id = res.json()["prompt_id"]

        # Poll /history/{prompt_id} + /queue
        t0 = time.monotonic()
        pct = 24
        history_entry = None
        while time.monotonic() - t0 < 600.0:
            h = client.get(f"{base_url}/history/{prompt_id}", timeout=15.0)
            if h.status_code == 200:
                hjson = h.json()
                if prompt_id in hjson:
                    history_entry = hjson[prompt_id]
                    break
            pct = min(92, pct + 4)
            progress_cb(pct, f"Rendering in ComfyUI ({int(time.monotonic() - t0)}s)...")
            time.sleep(1.0)

        if not history_entry:
            raise TimeoutError("ComfyUI workflow timed out after 10 minutes.")

        outputs_map = history_entry.get("outputs", {})
        target_node = str(manifest.get("output", {}).get("node", ""))
        chosen_files: list[dict[str, Any]] = []

        if target_node and target_node in outputs_map:
            node_out = outputs_map[target_node]
            chosen_files = node_out.get("images") or node_out.get("gifs") or node_out.get("audio") or []
        else:
            for node_out in outputs_map.values():
                for key in ("images", "gifs", "audio"):
                    if node_out.get(key):
                        chosen_files.extend(node_out[key])

        if not chosen_files:
            raise RuntimeError("ComfyUI completed, but no output media files were found.")

        saved_files: list[str] = []
        for idx, item in enumerate(chosen_files):
            fname = item["filename"]
            subfolder = item.get("subfolder", "")
            ftype = item.get("type", "output")
            view_res = client.get(
                f"{base_url}/view",
                params={"filename": fname, "subfolder": subfolder, "type": ftype},
                timeout=60.0,
            )
            view_res.raise_for_status()
            ext = Path(fname).suffix or ".png"
            out_name = f"comfy_{int(time.time())}_{idx}{ext}"
            out_path = out_dir / out_name
            out_path.write_bytes(view_res.content)
            saved_files.append(out_name)

        progress_cb(100, "Complete")
        out_spec = manifest.get("output", {})
        result: dict[str, Any] = {
            "media_type": out_spec.get("type", "image"),
            "media_file": saved_files[0],
            "gallery_files": saved_files,
            "summary": f"Rendered {len(saved_files)} output file(s) via ComfyUI.",
            "metrics": f"{time.monotonic() - t0:.1f}s · ComfyUI",
        }
        # If there was a primary uploaded image and compare mode is enabled, copy it for X-Ray comparison
        if out_spec.get("type") == "image_compare" and out_spec.get("compareInput"):
            src = inputs.get(out_spec["compareInput"])
            if src and Path(str(src)).exists():
                cmp_name = f"before_{int(time.time())}{Path(str(src)).suffix or '.png'}"
                shutil.copy2(str(src), out_dir / cmp_name)
                result["compare_file"] = cmp_name
        return result
