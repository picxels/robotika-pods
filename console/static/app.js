/* Robotika Lab Console — Dynamic Manifest Renderer & Run Controller */
(function () {
  let manifest = null;
  let values = {};
  let uploadedFiles = {}; // controlId -> File
  let previewUrls = {};   // controlId -> objectURL or sampleURL
  let activePresetIdx = 0;
  let bootReady = false;
  let isRunning = false;
  let activeResult = null;
  let showCompare = false;
  let showJson = false;
  let curtainPct = 50;

  const $ = (id) => document.getElementById(id);

  function showTip(msg) {
    $("tip-banner-text").textContent = msg;
    $("tip-banner").classList.remove("hidden");
  }

  function initTheme() {
    $("btn-theme-toggle").addEventListener("click", () => {
      const gallery = document.body.classList.toggle("theme-gallery");
      $("btn-theme-toggle").textContent = gallery ? "GALLERY PRINT" : "DARKROOM";
    });
    $("btn-tip-close").addEventListener("click", () => $("tip-banner").classList.add("hidden"));
    $("btn-pod-reminder").addEventListener("click", () => {
      showTip(
        "Cloud GPU pods bill by the minute while running. Once you download your outputs, click Stop / Terminate in your RunPod dashboard so you are never billed overnight."
      );
    });
    $("btn-adv-toggle").addEventListener("click", () => {
      const el = $("advanced-controls");
      const hidden = el.classList.toggle("hidden");
      $("adv-chevron").textContent = hidden ? "+" : "−";
    });
    $("btn-json-toggle").addEventListener("click", () => {
      showJson = !showJson;
      $("json-box").classList.toggle("hidden", !showJson || !activeResult?.json_data);
    });
    $("btn-compare-toggle").addEventListener("click", () => {
      showCompare = !showCompare;
      $("btn-compare-toggle").textContent = showCompare ? "SINGLE VIEW" : "COMPARE ORIGINAL";
      if (activeResult) renderResult(activeResult);
    });
    $("btn-run").addEventListener("click", startRun);
  }

  function computeComfyUrl(comfyPort) {
    const host = window.location.host;
    // RunPod HTTP proxy swaps -7860.proxy.runpod.net -> -8188.proxy.runpod.net
    if (host.includes("-7860.")) {
      return `${window.location.protocol}//${host.replace("-7860.", `-${comfyPort}.`)}`;
    }
    return `${window.location.protocol}//${window.location.hostname}:${comfyPort}`;
  }

  function applyPreset(idx) {
    if (!manifest?.presets?.[idx]) return;
    activePresetIdx = idx;
    const preset = manifest.presets[idx];
    uploadedFiles = {};
    values = { ...values, ...(preset.values || {}) };

    // Resolve sample thumbnails for file controls
    (manifest.controls || []).forEach((c) => {
      if (c.type === "file_image") {
        const v = values[c.id];
        const sample = (manifest.availableSamples || []).find((s) => s.name === v);
        if (sample) previewUrls[c.id] = sample.url;
      }
    });

    renderPresets();
    renderControls();
  }

  function renderPresets() {
    const row = $("preset-row");
    row.innerHTML = "";
    const presets = manifest?.presets || [];
    $("presets-wrap").classList.toggle("hidden", presets.length === 0);
    presets.forEach((p, idx) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip-btn" + (idx === activePresetIdx ? " active" : "");
      b.textContent = p.name;
      b.onclick = () => applyPreset(idx);
      row.appendChild(b);
    });
  }

  function buildControl(ctrl) {
    const grp = document.createElement("div");
    grp.className = "ctrl-group";
    const val = values[ctrl.id] ?? ctrl.default ?? "";

    const row = document.createElement("div");
    row.className = "ctrl-label-row";
    const lbl = document.createElement("label");
    lbl.textContent = ctrl.label;
    row.appendChild(lbl);

    let readout = null;
    if (ctrl.type === "slider") {
      readout = document.createElement("span");
      readout.className = "ctrl-readout";
      readout.textContent = String(val);
      row.appendChild(readout);
    }
    grp.appendChild(row);

    if (ctrl.type === "textarea") {
      const ta = document.createElement("textarea");
      ta.className = "rk-textarea";
      ta.value = val;
      ta.placeholder = ctrl.placeholder || "";
      ta.oninput = (e) => { values[ctrl.id] = e.target.value; };
      grp.appendChild(ta);
    } else if (ctrl.type === "text" || ctrl.type === "number") {
      const inp = document.createElement("input");
      inp.type = ctrl.type;
      inp.className = "rk-input";
      inp.value = val;
      inp.placeholder = ctrl.placeholder || "";
      if (ctrl.min !== undefined) inp.min = ctrl.min;
      if (ctrl.max !== undefined) inp.max = ctrl.max;
      if (ctrl.step !== undefined) inp.step = ctrl.step;
      inp.oninput = (e) => {
        values[ctrl.id] = ctrl.type === "number" ? (e.target.value === "" ? "" : Number(e.target.value)) : e.target.value;
      };
      grp.appendChild(inp);
    } else if (ctrl.type === "segmented") {
      const seg = document.createElement("div");
      seg.className = "seg-grid";
      seg.style.gridTemplateColumns = `repeat(${ctrl.options.length}, minmax(0, 1fr))`;
      ctrl.options.forEach((opt) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "seg-btn" + (val === opt.value ? " active" : "");
        b.textContent = opt.label;
        b.onclick = () => {
          values[ctrl.id] = opt.value;
          renderControls();
        };
        seg.appendChild(b);
      });
      grp.appendChild(seg);
    } else if (ctrl.type === "chips") {
      const wrap = document.createElement("div");
      wrap.className = "preset-row";
      ctrl.options.forEach((opt) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip-btn" + (val === opt.value ? " active" : "");
        b.textContent = opt.label;
        b.onclick = () => {
          values[ctrl.id] = opt.value;
          renderControls();
        };
        wrap.appendChild(b);
      });
      grp.appendChild(wrap);
    } else if (ctrl.type === "slider") {
      const sl = document.createElement("input");
      sl.type = "range";
      sl.className = "rk-slider";
      sl.min = ctrl.min;
      sl.max = ctrl.max;
      sl.step = ctrl.step ?? 1;
      sl.value = val;
      sl.oninput = (e) => {
        values[ctrl.id] = Number(e.target.value);
        if (readout) readout.textContent = e.target.value;
      };
      grp.appendChild(sl);
    } else if (ctrl.type === "toggle") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "toggle-btn";
      const on = Boolean(val);
      btn.innerHTML = `<span>${on ? "Enabled" : "Off"}</span>
        <span class="toggle-track ${on ? "on" : ""}"><span class="toggle-knob"></span></span>`;
      btn.onclick = () => {
        values[ctrl.id] = !Boolean(values[ctrl.id]);
        renderControls();
      };
      grp.appendChild(btn);
    } else if (ctrl.type === "file_image" || ctrl.type === "file_audio" || ctrl.type === "file_video") {
      const dz = document.createElement("label");
      dz.className = "dropzone";
      const accept = ctrl.type === "file_image" ? "image/*" : ctrl.type === "file_audio" ? "audio/*" : "video/*";
      const currentName = uploadedFiles[ctrl.id]?.name || (val ? `Sample: ${val}` : "Click or drop file...");

      const top = document.createElement("div");
      top.className = "dropzone-top";
      top.innerHTML = `<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${currentName}</span>
        <span class="dropzone-badge">UPLOAD</span>`;
      dz.appendChild(top);

      if (ctrl.type === "file_image" && previewUrls[ctrl.id]) {
        const img = document.createElement("img");
        img.src = previewUrls[ctrl.id];
        img.alt = "Selected input preview";
        img.className = "dropzone-thumb";
        dz.appendChild(img);
      }

      const finp = document.createElement("input");
      finp.type = "file";
      finp.accept = accept;
      finp.className = "hidden";
      const handleFile = (f) => {
        if (!f) return;
        uploadedFiles[ctrl.id] = f;
        values[ctrl.id] = f.name;
        if (ctrl.type === "file_image") {
          previewUrls[ctrl.id] = URL.createObjectURL(f);
        }
        renderControls();
      };
      finp.onchange = (e) => handleFile(e.target.files?.[0]);
      dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("dragover"); };
      dz.ondragleave = () => dz.classList.remove("dragover");
      dz.ondrop = (e) => {
        e.preventDefault();
        dz.classList.remove("dragover");
        handleFile(e.dataTransfer?.files?.[0]);
      };
      dz.appendChild(finp);
      grp.appendChild(dz);
    }

    if (ctrl.hint) {
      const p = document.createElement("p");
      p.className = "ctrl-hint";
      p.textContent = ctrl.hint;
      grp.appendChild(p);
    }
    return grp;
  }

  function renderControls() {
    const prim = $("primary-controls");
    const adv = $("advanced-controls");
    prim.innerHTML = "";
    adv.innerHTML = "";
    let hasAdv = false;

    (manifest?.controls || []).forEach((c) => {
      // Optional conditional visibility: showWhen: { field: value | [values] }
      if (c.showWhen) {
        const ok = Object.entries(c.showWhen).every(([k, allowed]) => {
          return Array.isArray(allowed) ? allowed.includes(values[k]) : values[k] === allowed;
        });
        if (!ok) return;
      }
      const el = buildControl(c);
      if (c.advanced) {
        hasAdv = true;
        adv.appendChild(el);
      } else {
        prim.appendChild(el);
      }
    });
    $("adv-wrap").classList.toggle("hidden", !hasAdv);
  }

  function updateRunButton() {
    const btn = $("btn-run");
    const lbl = $("btn-run-label");
    if (!bootReady) {
      btn.disabled = true;
      lbl.textContent = "DOWNLOADING WEIGHTS...";
    } else if (isRunning) {
      btn.disabled = true;
      lbl.textContent = "RUNNING ON GPU...";
    } else {
      btn.disabled = false;
      lbl.textContent = manifest?.ctaLabel || "RUN MODEL";
    }
  }

  async function pollStatus() {
    try {
      const res = await fetch("api/status");
      const data = await res.json();
      const boot = data.boot || {};
      const gpu = data.gpu || {};

      const isReady = boot.state === "ready";
      const isErr = boot.state === "error";
      bootReady = isReady;

      const dot = $("hdr-dot");
      dot.className = "status-dot" + (isErr ? " error" : isReady ? "" : " booting");
      $("hdr-status-text").textContent = isReady
        ? `READY · ${gpu.name || "GPU"}`
        : isErr
          ? "SETUP ERROR"
          : `SETTING UP · ${boot.percent ?? 10}%`;

      if (gpu.vram_used_gb !== null && gpu.vram_total_gb !== null) {
        $("run-vram").textContent = `VRAM ${gpu.vram_used_gb} / ${gpu.vram_total_gb} GB`;
      } else if (manifest?.vramLabel) {
        $("run-vram").textContent = manifest.vramLabel;
      }

      $("boot-card").classList.toggle("hidden", isReady);
      $("output-wrap").classList.toggle("hidden", !isReady);

      if (!isReady) {
        $("boot-bar").style.width = `${boot.percent ?? 10}%`;
        $("boot-pct").textContent = `${boot.percent ?? 10}%`;
        $("boot-msg").textContent = boot.message || "Preparing pod...";
        $("boot-eta").textContent = boot.eta || "";
        if (boot.log_tail) $("boot-log").textContent = boot.log_tail;
        const step = Number(boot.step || 1);
        [1, 2, 3].forEach((n) => {
          const el = $(`bstep-${n}`);
          el.className = "boot-step" + (n < step ? " done" : n === step ? " active" : "");
        });
      }
      updateRunButton();
    } catch {
      // transient network blip while pod warms up
    }
  }

  function renderResult(result) {
    activeResult = result;
    $("empty-state").classList.add("hidden");
    const slot = $("media-slot");
    slot.classList.remove("hidden");
    slot.innerHTML = "";

    $("stage-metrics").textContent = result.metrics || `${result.elapsed_s}s`;
    $("stage-metrics").classList.remove("hidden");

    if (result.media_url) {
      $("btn-download").href = result.media_url;
      $("btn-download").classList.remove("hidden");
    }
    const canCompare = Boolean(result.compare_url && result.media_url);
    $("btn-compare-toggle").classList.toggle("hidden", !canCompare);
    $("btn-json-toggle").classList.toggle("hidden", !result.json_data);

    if (result.media_type === "video" && result.media_url) {
      const vid = document.createElement("video");
      vid.src = result.media_url;
      vid.controls = true;
      vid.autoplay = true;
      vid.loop = true;
      vid.className = "stage-media";
      slot.appendChild(vid);
    } else if (result.media_type === "audio" && result.media_url) {
      const aud = document.createElement("audio");
      aud.src = result.media_url;
      aud.controls = true;
      aud.style.width = "90%";
      aud.style.margin = "40px 0";
      slot.appendChild(aud);
    } else if (canCompare && showCompare) {
      const box = document.createElement("div");
      box.className = "compare-box";
      const afterImg = document.createElement("img");
      afterImg.src = result.media_url;
      afterImg.className = "stage-media";
      afterImg.draggable = false;
      box.appendChild(afterImg);

      const ov = document.createElement("div");
      ov.className = "compare-overlay";
      ov.style.clipPath = `inset(0 ${100 - curtainPct}% 0 0)`;
      const beforeImg = document.createElement("img");
      beforeImg.src = result.compare_url;
      beforeImg.className = "stage-media";
      beforeImg.draggable = false;
      ov.appendChild(beforeImg);
      box.appendChild(ov);

      const line = document.createElement("div");
      line.className = "compare-divider";
      line.style.left = `${curtainPct}%`;
      line.innerHTML = '<div class="compare-knob">↔</div>';
      box.appendChild(line);

      let dragging = false;
      const move = (clientX) => {
        const rect = box.getBoundingClientRect();
        curtainPct = Math.max(5, Math.min(95, ((clientX - rect.left) / rect.width) * 100));
        ov.style.clipPath = `inset(0 ${100 - curtainPct}% 0 0)`;
        line.style.left = `${curtainPct}%`;
      };
      box.onpointerdown = (e) => { dragging = true; move(e.clientX); };
      window.addEventListener("pointermove", (e) => { if (dragging) move(e.clientX); });
      window.addEventListener("pointerup", () => { dragging = false; });
      slot.appendChild(box);
    } else if (result.media_url) {
      const img = document.createElement("img");
      img.src = result.media_url;
      img.alt = result.summary || "Model output";
      img.className = "stage-media";
      slot.appendChild(img);
    }

    $("caption-box").classList.remove("hidden");
    $("stage-summary").textContent = result.summary || "";
    if (result.tip) {
      $("stage-tip").textContent = result.tip;
      $("stage-tip").classList.remove("hidden");
    } else {
      $("stage-tip").classList.add("hidden");
    }

    if (result.json_data) {
      $("json-box").textContent = JSON.stringify(result.json_data, null, 2);
      $("json-box").classList.toggle("hidden", !showJson);
    } else {
      $("json-box").classList.add("hidden");
    }
  }

  async function refreshHistory() {
    try {
      const res = await fetch("api/history");
      const data = await res.json();
      const runs = data.runs || [];
      const list = $("history-list");
      list.innerHTML = "";
      $("btn-zip").classList.toggle("hidden", runs.length === 0);
      if (runs.length === 0) {
        list.innerHTML = '<span style="font-family:var(--rk-font-mono);font-size:11px;color:var(--rk-subtle);">None yet</span>';
        return;
      }
      runs.forEach((r) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip-btn" + (activeResult?.job_id === r.job_id ? " active" : "");
        b.textContent = r.label || "Run";
        b.onclick = () => { renderResult(r); refreshHistory(); };
        list.appendChild(b);
      });
    } catch {}
  }

  async function startRun() {
    if (!bootReady || isRunning) return;
    isRunning = true;
    updateRunButton();

    const pWrap = $("run-progress-wrap");
    pWrap.classList.remove("hidden");
    $("run-progress-bar").style.width = "8%";
    $("run-progress-pct").textContent = "8%";
    $("run-progress-msg").textContent = "Submitting to GPU...";

    try {
      const fd = new FormData();
      fd.append("values", JSON.stringify(values));
      Object.entries(uploadedFiles).forEach(([k, file]) => {
        fd.append("files", file);
        fd.append("file_keys", k);
      });

      const res = await fetch("api/run", { method: "POST", body: fd });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(err.detail || "Failed to start run");
      }
      const { job_id } = await res.json();

      // Poll job until done/error
      while (true) {
        await new Promise((r) => setTimeout(r, 450));
        const jr = await fetch(`api/jobs/${job_id}`);
        const job = await jr.json();
        $("run-progress-bar").style.width = `${job.progress || 10}%`;
        $("run-progress-pct").textContent = `${job.progress || 10}%`;
        $("run-progress-msg").textContent = job.message || "Working...";
        if (job.status === "done") {
          renderResult(job.result);
          await refreshHistory();
          break;
        }
        if (job.status === "error") {
          throw new Error(job.error || "Inference failed");
        }
      }
    } catch (err) {
      showTip(`Run failed: ${err.message}`);
    } finally {
      isRunning = false;
      pWrap.classList.add("hidden");
      updateRunButton();
    }
  }

  async function boot() {
    initTheme();
    try {
      const res = await fetch("api/manifest");
      manifest = await res.json();

      document.title = `Robotika Lab · ${manifest.title}`;
      $("hdr-issue").textContent = manifest.issue ? `ISSUE #${manifest.issue}` : "LAB CONSOLE";
      $("hdr-title").textContent = manifest.title || "Robotika Studio";
      $("boot-title").textContent = `Setting up ${manifest.title || "your studio"}...`;
      $("deck-summary").textContent = manifest.summary || "";
      $("run-est").textContent = manifest.estTime || "Ready on GPU";
      $("stage-label").textContent = manifest.output?.stageLabel || "DARKROOM OUTPUT";

      const isComfy = manifest.backend?.type === "comfyui";
      $("deck-backend").textContent = isComfy
        ? "COMFYUI ENGINE · NO NODES REQUIRED"
        : "PYTHON DIRECT RUNNER · ZERO TERMINAL";

      if (isComfy) {
        const comfyBtn = $("btn-comfy-nodes");
        comfyBtn.href = computeComfyUrl(manifest.backend.comfyPort || 8188);
        comfyBtn.classList.remove("hidden");
      }
      if (manifest.articleUrl) {
        const artBtn = $("btn-article-link");
        artBtn.href = manifest.articleUrl;
        artBtn.classList.remove("hidden");
      }

      // Seed defaults from controls, then apply preset #0 if present
      (manifest.controls || []).forEach((c) => {
        if (c.default !== undefined) values[c.id] = c.default;
      });
      if (manifest.presets && manifest.presets.length > 0) {
        applyPreset(0);
      } else {
        renderPresets();
        renderControls();
      }
    } catch (err) {
      showTip(`Could not load cartridge manifest: ${err.message}`);
    }

    await pollStatus();
    await refreshHistory();
    setInterval(pollStatus, 2500);
  }

  boot();
})();
