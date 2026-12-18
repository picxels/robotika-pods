# Robotika Pods — One-Click Cloud Studios for Robotika Magazine

[![Robotika Magazine](https://img.shields.io/badge/Robotika%20Magazine-Lab%20Console-d62328?style=flat-square)](https://robotikamagazine.com/topics/lab-tested)

**Robotika Pods** powers one-click, beginner-friendly GPU studios for [**Robotika Magazine**](https://robotikamagazine.com) Lab Tested issues. Instead of dropping readers into a raw Linux terminal or a 40-node ComfyUI graph, every template boots straight into the shared **Robotika Lab Console** on port `7860`:

- **Instant boot progress screen:** Shows live weight-download progress right away (zero confusing `502 Bad Gateway` wait pages).
- **Dynamic controls per issue:** One shared Darkroom UI reads each issue's `manifest.json` and renders only the presets, uploaders, sliders, and output viewers that model supports.
- **Works for both Python models and ComfyUI workflows:** ComfyUI runs headlessly under the hood with a discreet *Open ComfyUI Nodes* link for power users.

## Architecture

```text
boot.sh                  Universal RunPod entrypoint (starts :7860 immediately, runs cartridge setup.sh)
console/                 Shared FastAPI + Darkroom UI shell (zero external CDN dependencies)
  server.py              API server, job queue, GPU telemetry, session history & ZIP export
  comfy_adapter.py       Headless ComfyUI API mapper ({node, input} -> workflow_api.json)
  static/                Darkroom & Gallery Print UI + official ROBOTIKA wordmark
cartridges/<slug>/       Tiny per-issue cartridge (manifest.json + setup.sh + runner.py or workflow_api.json)
```

## Run Locally (Preview / Dev Mode)

```bash
pip install -r console/requirements.txt
ROBOTIKA_CARTRIDGE=molmo-3-3d-vision ROBOTIKA_MOCK=1 uvicorn server:app --app-dir console --port 7860
```

Open `http://localhost:7860` to preview the dynamic interface locally without downloading GPU weights.

## License

The Robotika Lab Console, adapters, and cartridge scripts are released under the **MIT License**. Upstream model weights and libraries installed at runtime remain governed by their respective licenses (noted in each cartridge's `manifest.json`).

## Live One-Click Studios

| Issue | Studio | Engine | Recommended GPU | License | Cloud Launch |
| :--- | :--- | :--- | :--- | :--- | :--- |
| [Issue #039](https://robotikamagazine.com/issues/2026-12-04-molmo-3-3d-vision) | **Molmo3-4B · 3D Spatial Vision** | Python Direct | NVIDIA RTX 4090 or RTX 5090 (16 GB+ VRAM) | Apache-2.0 | [Launch on RunPod →](https://console.runpod.io/deploy?template=pflmmyxnvm&type=gpu&ref=2zwqhnyf) |
