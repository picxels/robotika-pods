"""
Robotika Lab Cartridge Runner — Issue #039 AllenAI Molmo3-4B (Apache-2.0).
Bench-verified runner for 3D bounding boxes, 2D pointing, pixel segmentation
masks, metric point depth, and robot grasp affordances.
"""
from __future__ import annotations

import math
import shutil
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

MODEL_ID = "allenai/Molmo3-4B"

_MODEL = None
_PROCESSORS: dict[int, Any] = {}

# Distinct high-contrast Robotika palette (Lacquer Red leads, clean accents for multi-object scenes)
PALETTE = [
    (214, 35, 40),   # Lacquer Vermilion
    (16, 185, 129),  # Lab Emerald
    (56, 189, 248),  # Blueprint Cyan
    (245, 158, 11),  # Signal Amber
    (236, 72, 153),  # Neon Magenta
    (167, 139, 250), # Violet
]

# 8-corner cuboid edge pairs (0-3 front face, 4-7 back face)
BOX_EDGES = [
    (0, 1), (1, 2), (2, 3), (3, 0),
    (4, 5), (5, 6), (6, 7), (7, 4),
    (0, 4), (1, 5), (2, 6), (3, 7),
]


def _get_font(size: int = 16) -> ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/consolab.ttf",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _ensure_loaded(max_crops: int, progress_cb: Callable[[int, str], None]):
    global _MODEL
    import torch
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if _MODEL is None:
        progress_cb(12, "Loading Molmo3-4B (9.75 GB BF16) onto GPU...")
        device_map = "cuda:0" if torch.cuda.is_available() else "cpu"
        dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
        _MODEL = AutoModelForImageTextToText.from_pretrained(
            MODEL_ID,
            dtype=dtype,
            device_map=device_map,
            use_kernels=False,  # Mandatory bench-verified guardrail for transformers 5.27+
        )

    if max_crops not in _PROCESSORS:
        progress_cb(22, f"Initializing processor (max_crops={max_crops})...")
        _PROCESSORS[max_crops] = AutoProcessor.from_pretrained(MODEL_ID, max_crops=max_crops)

    return _MODEL, _PROCESSORS[max_crops]


def build_prompt(mode: str, target: str, use_known_fov: bool = False, hfov: float = 55.0, vfov: float = 36.0) -> str:
    clean = (target or "the main object").strip().rstrip(".")
    if mode == "box3d":
        if use_known_fov:
            return f"Find the 3D boxes for {clean}, vfov={float(vfov):.2f} and hfov={float(hfov):.2f}."
        return f"Find the 3D boxes for {clean}."
    if mode == "point":
        return f"Point to {clean}."
    if mode == "segment":
        return f"Segment {clean}."
    if mode == "depth":
        return f"Point to {clean} and tell me how far each is from the camera."
    if mode == "grasp":
        return f"Point to where a robot gripper should grasp {clean}."
    return clean


def _to_numpy(val: Any) -> np.ndarray | None:
    if val is None:
        return None
    if hasattr(val, "detach"):
        return val.detach().cpu().float().numpy()
    return np.asarray(val, dtype=np.float32)


def project_3d_box_corners(
    center: np.ndarray,
    size: np.ndarray,
    rotation: np.ndarray,
    img_w: int,
    img_h: int,
    hfov_deg: float,
    vfov_deg: float,
) -> list[tuple[float, float]] | None:
    """Project an oriented 3D bounding box (camera coords: X right, Y down, Z forward) to 8 pixel corners."""
    fx = (img_w / 2.0) / math.tan(math.radians(max(10.0, min(160.0, hfov_deg)) / 2.0))
    fy = (img_h / 2.0) / math.tan(math.radians(max(10.0, min(150.0, vfov_deg)) / 2.0))
    cx, cy = img_w / 2.0, img_h / 2.0

    sx, sy, sz = float(size[0]) / 2.0, float(size[1]) / 2.0, float(size[2]) / 2.0
    local_corners = np.array(
        [
            [-sx, -sy, -sz],
            [+sx, -sy, -sz],
            [+sx, +sy, -sz],
            [-sx, +sy, -sz],
            [-sx, -sy, +sz],
            [+sx, -sy, +sz],
            [+sx, +sy, +sz],
            [-sx, +sy, +sz],
        ],
        dtype=np.float32,
    )
    rot = np.asarray(rotation, dtype=np.float32).reshape(3, 3)
    cam_corners = (local_corners @ rot.T) + np.asarray(center, dtype=np.float32).reshape(1, 3)

    if np.any(cam_corners[:, 2] <= 0.05):
        return None

    u = fx * (cam_corners[:, 0] / cam_corners[:, 2]) + cx
    v = fy * (cam_corners[:, 1] / cam_corners[:, 2]) + cy
    return [(float(u[i]), float(v[i])) for i in range(8)]


def _draw_tag(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, color: tuple[int, int, int], font, img_w: int, img_h: int):
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 6, 3
    tx = max(4, min(img_w - tw - pad_x * 2 - 4, int(x)))
    ty = max(4, min(img_h - th - pad_y * 2 - 4, int(y) - th - pad_y * 2 - 4))
    draw.rectangle([tx, ty, tx + tw + pad_x * 2, ty + th + pad_y * 2], fill=color)
    draw.text((tx + pad_x, ty + pad_y - 1), text, fill=(255, 255, 255), font=font)


def render_grounding_overlay(
    image: Image.Image,
    elements: list[dict[str, Any]],
    show_labels: bool = True,
    fallback_hfov: float = 55.0,
    fallback_vfov: float = 36.0,
) -> tuple[Image.Image, dict[str, Any]]:
    """Render Molmo3 grounding elements (boxes_3d, segmentation, points, points_3d, points_normal) onto a copy of image."""
    base = image.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    w, h = base.size
    font_size = max(13, min(22, int(min(w, h) * 0.024)))
    font = _get_font(font_size)
    line_w = max(2, int(min(w, h) * 0.004))

    # Extract camera FOV if predicted
    hfov_deg, vfov_deg = float(fallback_hfov), float(fallback_vfov)
    camera_fov = None
    for el in elements:
        if el.get("type") == "camera" and el.get("fovs") is not None:
            fovs = _to_numpy(el["fovs"])
            if fovs is not None and fovs.size >= 2:
                hfov_deg = float(fovs.reshape(-1, 2)[0, 0])
                vfov_deg = float(fovs.reshape(-1, 2)[0, 1])
                camera_fov = {"hfov_deg": round(hfov_deg, 2), "vfov_deg": round(vfov_deg, 2)}
                break

    structured: dict[str, Any] = {
        "image_size": [w, h],
        "camera_fov": camera_fov or {"hfov_deg": round(hfov_deg, 2), "vfov_deg": round(vfov_deg, 2), "source": "input_or_default"},
        "detections": [],
    }

    # 1. Draw segmentation masks first so points/boxes sit crisply on top
    color_idx = 0
    for el in elements:
        if el.get("type") != "segmentation":
            continue
        label = el.get("label") or "segment"
        masks = el.get("masks") or []
        for m_idx, mask_tensor in enumerate(masks):
            mask_np = _to_numpy(mask_tensor)
            if mask_np is None:
                continue
            mask_bool = mask_np.astype(bool)
            if mask_bool.shape != (h, w):
                mask_img = Image.fromarray((mask_bool * 255).astype(np.uint8)).resize((w, h), Image.NEAREST)
                mask_bool = np.asarray(mask_img) > 127
            pix_count = int(mask_bool.sum())
            if pix_count == 0:
                continue

            col = PALETTE[color_idx % len(PALETTE)]
            color_idx += 1

            # Alpha fill
            arr = np.zeros((h, w, 4), dtype=np.uint8)
            arr[mask_bool] = [col[0], col[1], col[2], 95]
            overlay = Image.alpha_composite(overlay, Image.fromarray(arr, mode="RGBA"))

            # Crisp contour outline via simple 1-px neighbor diff
            edges = np.zeros_like(mask_bool)
            edges[1:, :] |= mask_bool[1:, :] ^ mask_bool[:-1, :]
            edges[:, 1:] |= mask_bool[:, 1:] ^ mask_bool[:, :-1]
            edge_arr = np.zeros((h, w, 4), dtype=np.uint8)
            edge_arr[edges] = [col[0], col[1], col[2], 245]
            overlay = Image.alpha_composite(overlay, Image.fromarray(edge_arr, mode="RGBA"))

            ys, xs = np.nonzero(mask_bool)
            cx, cy = float(xs.mean()), float(ys.min())
            structured["detections"].append({
                "type": "segmentation",
                "label": label,
                "pixels": pix_count,
                "area_pct": round((pix_count / float(w * h)) * 100.0, 2),
            })
            if show_labels:
                d_tmp = ImageDraw.Draw(overlay)
                _draw_tag(d_tmp, cx - 30, cy + 16, f"{label} ({pix_count:,} px)", col, font, w, h)

    combined = Image.alpha_composite(base, overlay).convert("RGB")
    draw = ImageDraw.Draw(combined)

    # 2. Draw 3D bounding boxes
    fx = (w / 2.0) / math.tan(math.radians(max(10.0, min(160.0, hfov_deg)) / 2.0))
    fy = (h / 2.0) / math.tan(math.radians(max(10.0, min(150.0, vfov_deg)) / 2.0))
    for el in elements:
        if el.get("type") != "boxes_3d":
            continue
        label = el.get("label") or "object"
        pts = _to_numpy(el.get("points"))
        depths = _to_numpy(el.get("depth"))
        sizes = _to_numpy(el.get("sizes"))
        rots = _to_numpy(el.get("rotations"))
        centers = _to_numpy(el.get("centers"))
        if pts is None or sizes is None or rots is None:
            continue

        pts = pts.reshape(-1, 2)
        sizes = sizes.reshape(-1, 3)
        rots = rots.reshape(-1, 3, 3)
        n = min(len(pts), len(sizes), len(rots))

        for i in range(n):
            col = PALETTE[color_idx % len(PALETTE)]
            color_idx += 1
            u_c, v_c = float(pts[i, 0]), float(pts[i, 1])
            z_m = float(depths[i]) if depths is not None and i < len(depths) else float("nan")
            sz = sizes[i]

            if centers is not None and i < len(centers):
                ctr = centers[i]
            elif math.isfinite(z_m) and z_m > 0:
                ctr = np.array([(u_c - w / 2.0) * z_m / fx, (v_c - h / 2.0) * z_m / fy, z_m], dtype=np.float32)
            else:
                continue

            corners = project_3d_box_corners(ctr, sz, rots[i], w, h, hfov_deg, vfov_deg)
            if corners:
                for a, b in BOX_EDGES:
                    draw.line([corners[a], corners[b]], fill=col, width=line_w)
                # Center anchor dot
                r = max(4, line_w + 1)
                draw.ellipse([u_c - r, v_c - r, u_c + r, v_c + r], fill=(255, 255, 255), outline=col, width=2)
                top_x = min(c[0] for c in corners)
                top_y = min(c[1] for c in corners)
            else:
                top_x, top_y = u_c, v_c

            dist_m = float(np.linalg.norm(ctr))
            dim_str = f"{sz[0]:.2f}×{sz[1]:.2f}×{sz[2]:.2f}m"
            structured["detections"].append({
                "type": "boxes_3d",
                "label": label,
                "center_px": [round(u_c, 1), round(v_c, 1)],
                "center_m": [round(float(ctr[0]), 3), round(float(ctr[1]), 3), round(float(ctr[2]), 3)],
                "distance_m": round(dist_m, 2),
                "size_m": [round(float(sz[0]), 2), round(float(sz[1]), 2), round(float(sz[2]), 2)],
            })
            if show_labels:
                _draw_tag(draw, top_x, top_y, f"{label} · {dist_m:.2f}m ({dim_str})", col, font, w, h)

    # 3. Draw 2D points, 3D depth points, and surface normal points
    for el in elements:
        etype = el.get("type")
        if etype not in ("points", "points_3d", "points_normal"):
            continue
        label = el.get("label") or "point"
        pts = _to_numpy(el.get("points"))
        if pts is None or pts.size == 0:
            continue
        pts = pts.reshape(-1, 2)
        depths = _to_numpy(el.get("depth")) if etype == "points_3d" else None
        normals = _to_numpy(el.get("normals")) if etype == "points_normal" else None

        col = PALETTE[color_idx % len(PALETTE)]
        color_idx += 1
        rad = max(10, int(min(w, h) * 0.018))

        for i in range(len(pts)):
            px, py = float(pts[i, 0]), float(pts[i, 1])
            # Crosshair reticle
            draw.ellipse([px - rad, py - rad, px + rad, py + rad], outline=col, width=line_w)
            draw.line([(px - rad - 5, py), (px - rad + 4, py)], fill=(255, 255, 255), width=2)
            draw.line([(px + rad - 4, py), (px + rad + 5, py)], fill=(255, 255, 255), width=2)
            draw.line([(px, py - rad - 5), (px, py - rad + 4)], fill=(255, 255, 255), width=2)
            draw.line([(px, py + rad - 4), (px, py + rad + 5)], fill=(255, 255, 255), width=2)
            draw.ellipse([px - 4, py - 4, px + 4, py + 4], fill=(255, 255, 255), outline=col, width=2)

            entry: dict[str, Any] = {
                "type": etype,
                "label": label,
                "x": round(px, 1),
                "y": round(py, 1),
            }
            tag = label
            if depths is not None and i < len(depths) and math.isfinite(float(depths[i])):
                d_m = float(depths[i])
                entry["depth_m"] = round(d_m, 2)
                tag = f"{label} · {d_m:.2f} m"
            elif normals is not None and i < len(normals):
                nvec = normals[i]
                entry["normal"] = [round(float(nvec[0]), 2), round(float(nvec[1]), 2), round(float(nvec[2]), 2)]
                tag = f"{label} · n=({nvec[0]:+.2f},{nvec[1]:+.2f},{nvec[2]:+.2f})"
                # Draw projected 2D normal arrow
                draw.line([(px, py), (px + float(nvec[0]) * 48, py + float(nvec[1]) * 48)], fill=(56, 189, 248), width=3)

            structured["detections"].append(entry)
            if show_labels:
                _draw_tag(draw, px + rad + 4, py, tag, col, font, w, h)

    return combined, structured


def run(
    inputs: dict[str, Any],
    out_dir: Path,
    progress_cb: Callable[[int, str], None],
    cartridge_dir: Path,
) -> dict[str, Any]:
    import torch

    t0 = time.monotonic()
    img_raw = inputs.get("image")
    if not img_raw or not Path(str(img_raw)).exists():
        raise ValueError("Please upload a photo or pick one of the preset examples first.")

    mode = str(inputs.get("mode", "box3d"))
    target = str(inputs.get("target", "the main object"))
    show_labels = bool(inputs.get("show_labels", True))
    max_crops = int(inputs.get("max_crops", 8))
    max_new_tokens = int(inputs.get("max_new_tokens", 512))
    use_known_fov = bool(inputs.get("use_known_fov", False))
    hfov = float(inputs.get("hfov", 55.0))
    vfov = float(inputs.get("vfov", 36.0))

    model, processor = _ensure_loaded(max_crops, progress_cb)

    progress_cb(38, "Preparing image tiles...")
    image = Image.open(str(img_raw)).convert("RGB")
    prompt = build_prompt(mode, target, use_known_fov=use_known_fov, hfov=hfov, vfov=vfov)

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": image},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    model_inputs = processor.apply_chat_template(
        messages,
        add_generation_prompt=True,
        tokenize=True,
        return_dict=True,
        return_tensors="pt",
        processor_kwargs={"return_metadata": True},
    )
    video_metadata = model_inputs.pop("video_metadata", None)
    model_inputs = model_inputs.to(model.device)

    progress_cb(55, f"Running Molmo3-4B ({mode}) on GPU...")
    t_gen = time.monotonic()
    with torch.inference_mode():
        out = model.generate(
            **model_inputs,
            max_new_tokens=max_new_tokens,
            do_sample=False,
            return_dict_in_generate=True,
        )
    gen_s = time.monotonic() - t_gen

    progress_cb(82, "Decoding spatial grounding & drawing overlay...")
    ids = out.sequences[:, model_inputs["input_ids"].shape[1]:]
    raw_text = processor.decode(ids[0], skip_special_tokens=True)
    elements = processor.post_process_grounding(
        ids,
        out.grounding,
        model_inputs,
        target_sizes=[[(image.height, image.width)]],
        video_metadata=video_metadata,
    )[0]

    rendered, structured = render_grounding_overlay(
        image,
        elements,
        show_labels=show_labels,
        fallback_hfov=hfov,
        fallback_vfov=vfov,
    )

    ts = int(time.time() * 1000)
    orig_name = f"molmo3_orig_{ts}.png"
    out_name = f"molmo3_{mode}_{ts}.png"
    image.save(out_dir / orig_name)
    rendered.save(out_dir / out_name)

    det_count = len(structured["detections"])
    tip = ""
    if det_count == 0:
        tip = "No grounding tags returned — try asking for 1 specific visible object (or raise Close-Up Detail to 24 for tiny parts)."
    elif mode == "box3d":
        tip = "Lab note: 3D Boxes are calibrated for room & street scale (0.5–6 m). For macro close-ups, switch to Depth (m) or Pinpoint."

    structured["prompt"] = prompt
    structured["raw_text"] = raw_text
    structured["gen_s"] = round(gen_s, 2)

    progress_cb(100, "Complete")
    return {
        "media_type": "vision_overlay",
        "media_file": out_name,
        "compare_file": orig_name,
        "summary": f"Found {det_count} spatial detection(s) for \"{target}\" in {gen_s:.2f}s.",
        "metrics": f"{gen_s:.2f}s · {det_count} hits · {image.width}×{image.height}",
        "raw_text": raw_text,
        "tip": tip,
        "json_data": structured,
        "label": f"{mode.upper()} · {target[:18]}",
    }
