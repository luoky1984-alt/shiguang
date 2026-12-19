const DEFAULT_LAYOUT = {
  frame: { left: 0.552, top: 0.140, width: 0.245, height: 0.720 },
  copy: { dx: 0.0, dy: 0.0, scale: 1.0 },
  signature: { right: 0.319, top: 0.613, scale: 1.0 },
};

const Workspace = {
  state: {
    photos: [],
    selectedPhotoIds: [null, null], // slot0=main in frame, slot1=outside figure
    styles: [],
    copies: [],
    presets: [],
    providers: [],
    templates: [],
    selectedStyleCode: "16",
    selectedCopyCode: "none",
    count: 2,
    pollTimer: null,
    signatureMode: "font",
    signatureFonts: [],
    signatureFont: "mashanzheng",
    signatureUpload: null,

    // Frame library & editor state
    frames: [],
    frameTextures: [],
    frameConfig: {
      preset_id: "auto",
      color: "#D6C6B0",
      texture: "matte",
      border_ratio: 0.018,
      custom_frame_id: "",
    },

    // Live preview & manual adjustment box state
    activeLayer: "frame", // "frame" | "copy" | "signature" | "none"
    layout: {
      frame: { ...DEFAULT_LAYOUT.frame },
      copy: { ...DEFAULT_LAYOUT.copy },
      signature: { ...DEFAULT_LAYOUT.signature },
    },
    layoutDirty: false,
    wallLumaCache: {},
    copyImgCache: {},
    copyInkBBox: { x0: 0.08, y0: 0.26, x1: 0.34, y1: 0.58 },
    _dragState: null,
  },

  async init() {
    this.bindEvents();
    await this.loadCatalogAndMeta();
    await Promise.all([this.loadSignatureFonts(), this.loadFrames()]);
    await this.loadPhotos();
    await this.loadTasks();
    this.updatePreview();
  },

  filledPhotoIds() {
    return this.state.selectedPhotoIds.filter(Boolean);
  },

  getOutputDims() {
    const w = Math.max(512, Math.min(4096, Number(document.getElementById("outputWidthInput")?.value) || 2000));
    const h = Math.max(512, Math.min(4096, Number(document.getElementById("outputHeightInput")?.value) || 1000));
    return { w, h, isWide: w >= Math.floor(h * 1.35) };
  },

  getDefaultFrameBox() {
    const { w, h, isWide } = this.getOutputDims();
    if (isWide) return { ...DEFAULT_LAYOUT.frame };
    const fh = 0.72;
    const fw = Math.min(0.68, (fh * h * 0.72) / Math.max(1, w));
    return { left: (1 - fw) / 2, top: 0.14, width: fw, height: fh };
  },

  bindEvents() {
    this.bindPhotoSlots();
    this.bindFrameEditor();
    this.bindPreviewStage();

    document.getElementById("btnClearSelectedPhotos").addEventListener("click", () => {
      this.state.selectedPhotoIds = [null, null];
      this.renderPhotos();
      this.updatePreview();
    });

    document.getElementById("btnApplyRecommendedCopy").addEventListener("click", () => {
      const style = this.state.styles.find((s) => s.code === this.state.selectedStyleCode);
      if (style && style.recommended_copy_code) {
        this.state.selectedCopyCode = style.recommended_copy_code;
        this.renderCopies();
        this.updatePreview();
        showToast(`已切换到推荐文案：${style.recommended_copy_code}`);
      } else {
        showToast("当前墙款无指定推荐文案（如 09 号墙无同名《悦己》），可自由选择");
      }
    });

    document.getElementById("aspectPresetSelect").addEventListener("change", (e) => {
      const preset = this.state.presets.find((p) => p.id === e.target.value);
      if (preset) {
        document.getElementById("outputWidthInput").value = preset.width;
        document.getElementById("outputHeightInput").value = preset.height;
        if (!this.state.layoutDirty) {
          this.state.layout.frame = this.getDefaultFrameBox();
        }
        this.updatePreview();
      }
    });

    ["outputWidthInput", "outputHeightInput"].forEach((id) => {
      document.getElementById(id)?.addEventListener("input", () => {
        if (!this.state.layoutDirty) {
          this.state.layout.frame = this.getDefaultFrameBox();
        }
        this.updatePreview();
      });
    });

    document.getElementById("countPills").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-count]");
      if (!btn) return;
      this.state.count = Number(btn.dataset.count);
      document.getElementById("countDisplay").textContent = this.state.count;
      document.querySelectorAll("#countPills .pill").forEach((p) => p.classList.toggle("active", p === btn));
    });

    document.getElementById("btnPreviewPrimarySlot")?.addEventListener("click", (e) => {
      e.stopPropagation();
      this.openPrimaryPreviewModal();
    });
    document.getElementById("btnPreviewPrimaryFromStage")?.addEventListener("click", () => {
      this.openPrimaryPreviewModal();
    });

    document.getElementById("btnSubmitTask").addEventListener("click", () => this.submitTask());
    this.bindSignature();
    document.getElementById("btnRefreshTasks").addEventListener("click", () => this.loadTasks());
  },

  /* ==================== Frame Library & Editor ==================== */
  async loadFrames() {
    try {
      const res = await API.get("/api/frames");
      this.state.frames = res.items || [];
      this.state.frameTextures = res.textures || [];
      this.renderFrames();
      this.renderFrameControls();
    } catch (err) {
      console.error("loadFrames failed:", err);
    }
  },

  bindFrameEditor() {
    const uploadBtn = document.getElementById("btnUploadCustomFrame");
    const fileInput = document.getElementById("customFrameFileInput");
    uploadBtn?.addEventListener("click", () => fileInput?.click());
    fileInput?.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      fileInput.value = "";
      if (!file) return;
      await this.uploadCustomFrame(file);
    });

    document.getElementById("btnResetFrame")?.addEventListener("click", () => {
      this.selectFramePreset("auto");
      showToast("已恢复画框智能协调设置");
    });

    document.getElementById("frameColorSwatches")?.addEventListener("click", (e) => {
      const dot = e.target.closest("[data-color]");
      if (!dot) return;
      const color = dot.dataset.color;
      this.state.frameConfig.color = color;
      this.state.frameConfig.custom_frame_id = "";
      if (String(this.state.frameConfig.preset_id).startsWith("frm_")) {
        this.state.frameConfig.preset_id = "auto";
      }
      this.renderFrameControls();
      this.updatePreview();
    });

    document.getElementById("frameColorPicker")?.addEventListener("input", (e) => {
      this.state.frameConfig.color = e.target.value.toUpperCase();
      this.state.frameConfig.custom_frame_id = "";
      if (String(this.state.frameConfig.preset_id).startsWith("frm_")) {
        this.state.frameConfig.preset_id = "auto";
      }
      this.renderFrameControls();
      this.updatePreview();
    });

    document.getElementById("frameBorderSlider")?.addEventListener("input", (e) => {
      this.state.frameConfig.border_ratio = Number(e.target.value);
      this.renderFrameControls();
      this.updatePreview();
    });
  },

  async uploadCustomFrame(file) {
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await API.request("/api/frames", { method: "POST", body: fd });
      showToast(`自定义相框「${res.item.name}」已上传`);
      await this.loadFrames();
      this.selectFramePreset(res.item.id);
    } catch (err) {
      showToast(`上传相框失败：${err.message}`);
    }
  },

  selectFramePreset(frameId) {
    const item = this.state.frames.find((f) => f.id === frameId);
    if (!item) return;
    if (item.is_builtin) {
      this.state.frameConfig = {
        preset_id: item.id,
        color: (item.color || "#D6C6B0").toUpperCase(),
        texture: item.texture || "matte",
        border_ratio: Number(item.border_ratio || 0.018),
        custom_frame_id: "",
      };
    } else {
      this.state.frameConfig = {
        ...this.state.frameConfig,
        preset_id: item.id,
        custom_frame_id: item.id,
      };
    }
    this.renderFrames();
    this.renderFrameControls();
    this.updatePreview();
  },

  renderFrames() {
    const grid = document.getElementById("framesGrid");
    if (!grid) return;
    const activeId = this.state.frameConfig.custom_frame_id || this.state.frameConfig.preset_id || "auto";
    const cur = this.state.frames.find((f) => f.id === activeId);
    const label = document.getElementById("selectedFrameLabel");
    if (label) label.textContent = cur ? cur.name : "智能匹配";

    grid.innerHTML = this.state.frames
      .map(
        (f) => `<div class="frame-card ${f.id === activeId ? "selected" : ""}" data-frame-id="${escHtml(f.id)}">
          ${!f.is_builtin ? `<button type="button" class="del-mini" data-del-frame="${escHtml(f.id)}" title="删除自定义相框">×</button>` : ""}
          <img src="${f.thumb_url}" alt="${escHtml(f.name)}" />
          <div class="cap">
            <div class="cap-title">${escHtml(f.name)}</div>
            <div class="cap-sub">${escHtml(f.subtitle || "")}</div>
          </div>
        </div>`
      )
      .join("");

    grid.querySelectorAll("[data-frame-id]").forEach((el) => {
      el.addEventListener("click", async (e) => {
        const delBtn = e.target.closest("[data-del-frame]");
        if (delBtn) {
          e.stopPropagation();
          const fid = delBtn.dataset.delFrame;
          try {
            await API.del(`/api/frames/${fid}`);
            showToast("已删除自定义相框");
            if (this.state.frameConfig.custom_frame_id === fid) {
              this.selectFramePreset("auto");
            }
            await this.loadFrames();
          } catch (err) {
            showToast(`删除失败：${err.message}`);
          }
          return;
        }
        this.selectFramePreset(el.dataset.frameId);
      });
    });
  },

  renderFrameControls() {
    const cfg = this.state.frameConfig;
    const color = (cfg.color || "#D6C6B0").toUpperCase();
    const picker = document.getElementById("frameColorPicker");
    const hexEl = document.getElementById("frameColorHex");
    if (picker) picker.value = color;
    if (hexEl) hexEl.textContent = color;

    document.querySelectorAll("#frameColorSwatches .swatch-dot").forEach((dot) => {
      dot.classList.toggle("active", (dot.dataset.color || "").toUpperCase() === color);
    });

    const texWrap = document.getElementById("frameTexturePills");
    if (texWrap && this.state.frameTextures.length) {
      texWrap.innerHTML = this.state.frameTextures
        .map(
          (t) => `<button type="button" class="tex-pill ${cfg.texture === t.id ? "active" : ""}" data-texture="${t.id}" title="${escHtml(t.desc)}">${escHtml(t.name)}</button>`
        )
        .join("");
      texWrap.querySelectorAll("[data-texture]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.state.frameConfig.texture = btn.dataset.texture;
          this.state.frameConfig.custom_frame_id = "";
          if (String(this.state.frameConfig.preset_id).startsWith("frm_")) {
            this.state.frameConfig.preset_id = "auto";
          }
          this.renderFrameControls();
          this.updatePreview();
        });
      });
    }

    const br = Number(cfg.border_ratio || 0.018);
    const slider = document.getElementById("frameBorderSlider");
    const valEl = document.getElementById("frameBorderVal");
    if (slider) slider.value = br.toFixed(3);
    if (valEl) {
      const approxPx = Math.round(br * 1000);
      valEl.textContent = `${approxPx}px · ${(br * 100).toFixed(1)}%`;
    }
  },

  /* ==================== Live Preview & Manual Gizmo ==================== */
  bindPreviewStage() {
    document.getElementById("previewLayerPills")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-layer]");
      if (!btn) return;
      this.setActiveLayer(btn.dataset.layer);
    });

    document.getElementById("btnResetLayout")?.addEventListener("click", () => {
      this.state.layout = {
        frame: this.getDefaultFrameBox(),
        copy: { ...DEFAULT_LAYOUT.copy },
        signature: { ...DEFAULT_LAYOUT.signature },
      };
      this.state.layoutDirty = false;
      this.updatePreview();
      showToast("已恢复标准默认构图");
    });

    // Clicking layers directly selects them for editing
    ["previewFrameLayer", "previewSigLayer"].forEach((id) => {
      document.getElementById(id)?.addEventListener("pointerdown", (e) => {
        const layer = e.currentTarget.dataset.layer;
        if (layer && this.state.activeLayer !== layer) {
          this.setActiveLayer(layer);
        }
      });
    });

    // Drag & 4-corner resize on the Gizmo overlay
    const gizmo = document.getElementById("previewGizmo");
    const stage = document.getElementById("previewStage");
    if (gizmo && stage) {
      gizmo.addEventListener("pointerdown", (e) => {
        const layer = this.state.activeLayer;
        if (!layer || layer === "none") return;
        e.preventDefault();
        e.stopPropagation();
        const rect = stage.getBoundingClientRect();
        const handle = e.target.closest("[data-handle]")?.dataset.handle || "move";
        this.state._dragState = {
          layer,
          handle,
          startX: e.clientX,
          startY: e.clientY,
          stageW: Math.max(1, rect.width),
          stageH: Math.max(1, rect.height),
          origFrame: { ...this.state.layout.frame },
          origCopy: { ...this.state.layout.copy },
          origSig: { ...this.state.layout.signature },
        };
        gizmo.setPointerCapture?.(e.pointerId);
      });

      window.addEventListener("pointermove", (e) => {
        const d = this.state._dragState;
        if (!d) return;
        const dx = (e.clientX - d.startX) / d.stageW;
        const dy = (e.clientY - d.startY) / d.stageH;
        this.state.layoutDirty = true;

        if (d.layer === "frame") {
          const o = d.origFrame;
          if (d.handle === "move") {
            this.state.layout.frame.left = this._clamp(o.left + dx, 0.02, 0.96 - o.width);
            this.state.layout.frame.top = this._clamp(o.top + dy, 0.02, 0.96 - o.height);
          } else {
            const signX = d.handle.includes("e") ? 1 : -1;
            const signY = d.handle.includes("s") ? 1 : -1;
            const delta = (dx * signX + dy * signY) * 0.65;
            const scale = this._clamp(1 + delta * 2.2, 0.45, 1.65);
            const nw = this._clamp(o.width * scale, 0.12, 0.85);
            const nh = this._clamp(o.height * scale, 0.18, 0.92);
            const cx = o.left + o.width / 2;
            const cy = o.top + o.height / 2;
            this.state.layout.frame = {
              width: nw,
              height: nh,
              left: this._clamp(cx - nw / 2, 0.02, 0.98 - nw),
              top: this._clamp(cy - nh / 2, 0.02, 0.98 - nh),
            };
          }
        } else if (d.layer === "copy") {
          const o = d.origCopy;
          if (d.handle === "move") {
            this.state.layout.copy.dx = this._clamp(o.dx + dx, -0.35, 0.55);
            this.state.layout.copy.dy = this._clamp(o.dy + dy, -0.35, 0.35);
          } else {
            const signX = d.handle.includes("e") ? 1 : -1;
            const signY = d.handle.includes("s") ? 1 : -1;
            const delta = (dx * signX + dy * signY) * 0.8;
            this.state.layout.copy.scale = this._clamp(o.scale * (1 + delta * 2.0), 0.55, 1.75);
          }
        } else if (d.layer === "signature") {
          const o = d.origSig;
          if (d.handle === "move") {
            this.state.layout.signature.right = this._clamp(o.right + dx, 0.10, 0.96);
            this.state.layout.signature.top = this._clamp(o.top + dy, 0.05, 0.90);
          } else {
            const signX = d.handle.includes("e") ? 1 : -1;
            const signY = d.handle.includes("s") ? 1 : -1;
            const delta = (dx * signX + dy * signY) * 1.2;
            this.state.layout.signature.scale = this._clamp(o.scale * (1 + delta * 2.2), 0.55, 2.0);
          }
        }
        this.updatePreview();
      });

      window.addEventListener("pointerup", () => {
        this.state._dragState = null;
      });
    }

    // Fine-tune sliders
    const onSlider = () => {
      const layer = this.state.activeLayer;
      if (!layer || layer === "none") return;
      const vx = Number(document.getElementById("ftRangeX").value);
      const vy = Number(document.getElementById("ftRangeY").value);
      const vs = Number(document.getElementById("ftRangeScale").value) / 100;
      this.state.layoutDirty = true;

      if (layer === "frame") {
        const def = this.getDefaultFrameBox();
        const nw = this._clamp(def.width * vs, 0.12, 0.85);
        const nh = this._clamp(def.height * vs, 0.18, 0.92);
        this.state.layout.frame = {
          left: this._clamp(vx / 100, 0.02, 0.98 - nw),
          top: this._clamp(vy / 100, 0.02, 0.98 - nh),
          width: nw,
          height: nh,
        };
      } else if (layer === "copy") {
        this.state.layout.copy = {
          dx: this._clamp((vx - 50) / 100, -0.35, 0.55),
          dy: this._clamp((vy - 50) / 100, -0.35, 0.35),
          scale: this._clamp(vs, 0.55, 1.75),
        };
      } else if (layer === "signature") {
        this.state.layout.signature = {
          right: this._clamp(vx / 100, 0.10, 0.96),
          top: this._clamp(vy / 100, 0.05, 0.90),
          scale: this._clamp(vs, 0.55, 2.0),
        };
      }
      this.updatePreview();
    };
    ["ftRangeX", "ftRangeY", "ftRangeScale"].forEach((id) => {
      document.getElementById(id)?.addEventListener("input", onSlider);
    });
  },

  setActiveLayer(layer) {
    this.state.activeLayer = layer;
    document.querySelectorAll("#previewLayerPills [data-layer]").forEach((b) => {
      b.classList.toggle("active", b.dataset.layer === layer);
    });
    this.updateGizmoAndSliders();
  },

  _clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  },

  _deriveMatHex(hex) {
    const clean = (hex || "#D6C6B0").replace("#", "");
    const r = parseInt(clean.slice(0, 2), 16) || 214;
    const g = parseInt(clean.slice(2, 4), 16) || 198;
    const b = parseInt(clean.slice(4, 6), 16) || 176;
    const luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    if (luma < 52) {
      return `rgb(${Math.min(255, r + 18)}, ${Math.min(255, g + 17)}, ${Math.min(255, b + 16)})`;
    }
    return `rgb(${Math.round(242 * 0.85 + r * 0.15)}, ${Math.round(238 * 0.85 + g * 0.15)}, ${Math.round(231 * 0.85 + b * 0.15)})`;
  },

  _estimateWallLuma(styleCode, imgEl) {
    if (this.state.wallLumaCache[styleCode] !== undefined) {
      return this.state.wallLumaCache[styleCode];
    }
    try {
      const c = document.createElement("canvas");
      c.width = 32;
      c.height = 16;
      const ctx = c.getContext("2d");
      ctx.drawImage(imgEl, 0, 0, 32, 16);
      const data = ctx.getImageData(0, 2, 14, 12).data;
      let sum = 0;
      let n = 0;
      for (let i = 0; i < data.length; i += 4) {
        sum += 0.2126 * data[i] + 0.7152 * data[i + 1] + 0.0722 * data[i + 2];
        n++;
      }
      const luma = n ? sum / n : 120;
      this.state.wallLumaCache[styleCode] = luma;
      return luma;
    } catch {
      return 120;
    }
  },

  renderCopyPreviewCanvas(copyCode, isDarkWall) {
    const canvas = document.getElementById("previewCopyCanvas");
    if (!canvas) return;
    const { w, h } = this.getOutputDims();
    const cw = 800;
    const ch = Math.max(240, Math.round((800 * h) / Math.max(1, w)));
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, cw, ch);

    if (!copyCode || copyCode === "none") return;
    const copyItem = this.state.copies.find((c) => c.code === copyCode);
    if (!copyItem) return;

    const drawFromImg = (img) => {
      // Offscreen render to extract ink alpha & remove white background
      const off = document.createElement("canvas");
      off.width = cw;
      off.height = ch;
      const octx = off.getContext("2d");
      // Cover-fit copy image just like ImageOps.fit
      const scaleCover = Math.max(cw / img.naturalWidth, ch / img.naturalHeight);
      const dw = img.naturalWidth * scaleCover;
      const dh = img.naturalHeight * scaleCover;
      octx.drawImage(img, (cw - dw) / 2, (ch - dh) / 2, dw, dh);

      const imgData = octx.getImageData(0, 0, cw, ch);
      const d = imgData.data;
      const inkR = isDarkWall ? 242 : 34;
      const inkG = isDarkWall ? 236 : 30;
      const inkB = isDarkWall ? 224 : 27;
      let minX = cw, minY = ch, maxX = 0, maxY = 0;

      for (let y = 0; y < ch; y++) {
        for (let x = 0; x < cw; x++) {
          const i = (y * cw + x) * 4;
          const gray = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
          const a = gray > 225 ? 0 : Math.min(230, Math.round((230 - gray) * 1.15));
          d[i] = inkR;
          d[i + 1] = inkG;
          d[i + 2] = inkB;
          d[i + 3] = a;
          if (a > 24) {
            if (x < minX) minX = x;
            if (y < minY) minY = y;
            if (x > maxX) maxX = x;
            if (y > maxY) maxY = y;
          }
        }
      }
      octx.putImageData(imgData, 0, 0);

      if (maxX > minX && maxY > minY) {
        this.state.copyInkBBox = { x0: minX / cw, y0: minY / ch, x1: maxX / cw, y1: maxY / ch };
      }

      // Apply user copy layout override (dx, dy, scale) around content center
      const cp = this.state.layout.copy;
      const b = this.state.copyInkBBox;
      const cx = ((b.x0 + b.x1) / 2) * cw;
      const cy = ((b.y0 + b.y1) / 2) * ch;

      ctx.clearRect(0, 0, cw, ch);
      ctx.save();
      ctx.translate(cx + cp.dx * cw, cy + cp.dy * ch);
      ctx.scale(cp.scale, cp.scale);
      ctx.translate(-cx, -cy);
      ctx.drawImage(off, 0, 0);
      ctx.restore();
      this.updateGizmoAndSliders();
    };

    const cached = this.state.copyImgCache[copyCode];
    if (cached && cached.complete && cached.naturalWidth > 0) {
      drawFromImg(cached);
    } else {
      const img = new Image();
      img.crossOrigin = "anonymous";
      img.onload = () => {
        this.state.copyImgCache[copyCode] = img;
        if (this.state.selectedCopyCode === copyCode) {
          drawFromImg(img);
        }
      };
      img.src = copyItem.image_url;
    }
  },

  updatePreview() {
    const stage = document.getElementById("previewStage");
    if (!stage) return;

    const { w, h, isWide } = this.getOutputDims();
    stage.style.aspectRatio = `${w} / ${h}`;
    const aspectLabel = document.getElementById("aspectPresetSelect")?.value || "";
    const ratioBadge = document.getElementById("previewRatioBadge");
    if (ratioBadge) ratioBadge.textContent = `${aspectLabel} · ${w}×${h}`;

    // 1. Wall background
    const style = this.state.styles.find((s) => s.code === this.state.selectedStyleCode);
    const wallImg = document.getElementById("previewWallImg");
    let wallLuma = this.state.wallLumaCache[this.state.selectedStyleCode] ?? 110;
    if (style && wallImg) {
      if (wallImg.dataset.styleCode !== style.code) {
        wallImg.dataset.styleCode = style.code;
        wallImg.crossOrigin = "anonymous";
        wallImg.onload = () => {
          this.state.wallLumaCache[style.code] = this._estimateWallLuma(style.code, wallImg);
          this.updatePreview();
        };
        wallImg.src = style.image_url;
      } else if (wallImg.complete && wallImg.naturalWidth > 0) {
        wallLuma = this._estimateWallLuma(style.code, wallImg);
      }
    }
    const isDarkWall = wallLuma < 115;

    // 2. Copy layer
    this.renderCopyPreviewCanvas(this.state.selectedCopyCode, isDarkWall);

    // 3. Frame + Primary photo layer
    const fr = this.state.layout.frame;
    const frameLayer = document.getElementById("previewFrameLayer");
    const frameOuter = document.getElementById("previewFrameOuter");
    const frameMat = document.getElementById("previewFrameMat");
    const primaryImg = document.getElementById("previewPrimaryImg");
    const placeholder = document.getElementById("previewPrimaryPlaceholder");
    const customOverlay = document.getElementById("previewCustomFrameOverlay");

    if (frameLayer && frameOuter && frameMat) {
      frameLayer.style.left = `${fr.left * 100}%`;
      frameLayer.style.top = `${fr.top * 100}%`;
      frameLayer.style.width = `${fr.width * 100}%`;
      frameLayer.style.height = `${fr.height * 100}%`;

      const stageRect = stage.getBoundingClientRect();
      const fwPx = Math.max(80, stageRect.width * fr.width);
      const cfg = this.state.frameConfig;
      const customFrame = cfg.custom_frame_id
        ? this.state.frames.find((f) => f.id === cfg.custom_frame_id)
        : null;

      if (customFrame && customOverlay) {
        frameOuter.style.padding = "0px";
        frameOuter.style.backgroundColor = "transparent";
        frameOuter.className = "preview-frame-outer";
        frameMat.style.padding = "10%";
        frameMat.style.backgroundColor = "#f4f0ea";
        customOverlay.src = customFrame.image_url;
        customOverlay.classList.remove("hidden");
      } else {
        if (customOverlay) customOverlay.classList.add("hidden");
        const br = Number(cfg.border_ratio || 0.018);
        const borderPx = Math.max(3, Math.round(fwPx * br));
        const matPx = Math.max(4, Math.round(fwPx * Math.max(0.014, 0.028 - (br - 0.018) * 0.25)));
        frameOuter.style.padding = `${borderPx}px`;
        frameOuter.style.backgroundColor = cfg.color || "#D6C6B0";
        frameOuter.className = `preview-frame-outer tex-${cfg.texture || "matte"}`;
        frameMat.style.padding = `${matPx}px`;
        frameMat.style.backgroundColor = this._deriveMatHex(cfg.color || "#D6C6B0");
      }

      const primaryId = this.state.selectedPhotoIds[0];
      const primaryPhoto = primaryId ? this.state.photos.find((p) => p.id === primaryId) : null;
      if (primaryPhoto && primaryImg && placeholder) {
        if (primaryImg.dataset.photoId !== primaryPhoto.id) {
          primaryImg.dataset.photoId = primaryPhoto.id;
          primaryImg.src = primaryPhoto.image_url;
        }
        primaryImg.classList.remove("hidden");
        placeholder.classList.add("hidden");
      } else if (primaryImg && placeholder) {
        primaryImg.classList.add("hidden");
        placeholder.classList.remove("hidden");
      }
    }

    // 4. Outside full-body photo indicator
    const outsideEl = document.getElementById("previewOutsideIndicator");
    const outsideImg = document.getElementById("previewOutsideImg");
    const secId = this.state.selectedPhotoIds[1];
    const secPhoto = secId ? this.state.photos.find((p) => p.id === secId) : null;
    if (outsideEl && outsideImg) {
      if (secPhoto && isWide) {
        outsideImg.src = secPhoto.thumb_url;
        const leftPct = this._clamp((fr.left + fr.width + 0.02) * 100, 74, 86);
        outsideEl.style.left = `${leftPct}%`;
        outsideEl.classList.remove("hidden");
      } else {
        outsideEl.classList.add("hidden");
      }
    }

    // 5. Signature layer
    const sigLayer = document.getElementById("previewSigLayer");
    const sigTextEl = document.getElementById("previewSigText");
    const sigImgEl = document.getElementById("previewSigImg");
    if (sigLayer && sigTextEl && sigImgEl) {
      const sg = this.state.layout.signature;
      const stageRect = stage.getBoundingClientRect();
      const stageH = Math.max(200, stageRect.height || 360);
      const fontSizePx = Math.max(12, Math.round(stageH * 0.048 * sg.scale));

      sigLayer.style.right = `${(1 - sg.right) * 100}%`;
      sigLayer.style.top = `${sg.top * 100}%`;
      sigLayer.style.height = `${Math.max(22, Math.round(stageH * 0.06 * sg.scale))}px`;

      const mode = this.state.signatureMode;
      const typed = (document.getElementById("signatureInput")?.value || "").trim();

      if (mode === "upload" && this.state.signatureUpload) {
        sigLayer.classList.remove("hidden");
        sigTextEl.classList.add("hidden");
        sigImgEl.classList.remove("hidden");
        sigImgEl.src = this.state.signatureUpload.preview_url;
        sigImgEl.style.filter = isDarkWall ? "invert(1) brightness(1.15) opacity(0.88)" : "opacity(0.88)";
      } else if (mode === "font" && typed) {
        sigLayer.classList.remove("hidden");
        sigImgEl.classList.add("hidden");
        sigTextEl.classList.remove("hidden");
        const fontMeta = this.state.signatureFonts.find((f) => f.id === this.state.signatureFont);
        sigTextEl.style.fontFamily = fontMeta ? `'${fontMeta.family}', cursive` : "cursive";
        sigTextEl.style.fontSize = `${fontSizePx}px`;
        sigTextEl.style.color = isDarkWall ? "rgba(236, 228, 214, 0.90)" : "rgba(42, 34, 28, 0.88)";
        sigTextEl.textContent = typed;
      } else {
        sigLayer.classList.add("hidden");
      }
    }

    this.updateGizmoAndSliders();
  },

  updateGizmoAndSliders() {
    const gizmo = document.getElementById("previewGizmo");
    const label = document.getElementById("gizmoLabel");
    const bar = document.getElementById("previewFinetuneBar");
    if (!gizmo || !label || !bar) return;

    const layer = this.state.activeLayer;
    if (!layer || layer === "none") {
      gizmo.classList.add("hidden");
      bar.style.opacity = "0.55";
      return;
    }
    bar.style.opacity = "1";
    gizmo.classList.remove("hidden");

    const rx = document.getElementById("ftRangeX");
    const ry = document.getElementById("ftRangeY");
    const rs = document.getElementById("ftRangeScale");
    const vx = document.getElementById("ftValX");
    const vy = document.getElementById("ftValY");
    const vs = document.getElementById("ftValScale");

    if (layer === "frame") {
      const fr = this.state.layout.frame;
      const def = this.getDefaultFrameBox();
      gizmo.style.left = `${fr.left * 100}%`;
      gizmo.style.top = `${fr.top * 100}%`;
      gizmo.style.width = `${fr.width * 100}%`;
      gizmo.style.height = `${fr.height * 100}%`;
      label.textContent = "相框 · 拖拽移动 / 拖动角点缩放";
      const scalePct = Math.round((fr.width / Math.max(0.05, def.width)) * 100);
      rx.value = (fr.left * 100).toFixed(1);
      ry.value = (fr.top * 100).toFixed(1);
      rs.value = this._clamp(scalePct, 50, 170);
      vx.textContent = `${(fr.left * 100).toFixed(1)}%`;
      vy.textContent = `${(fr.top * 100).toFixed(1)}%`;
      vs.textContent = `${scalePct}%`;
    } else if (layer === "copy") {
      const cp = this.state.layout.copy;
      const b = this.state.copyInkBBox;
      const bw = Math.max(0.16, (b.x1 - b.x0) * cp.scale);
      const bh = Math.max(0.18, (b.y1 - b.y0) * cp.scale);
      const cx = (b.x0 + b.x1) / 2 + cp.dx;
      const cy = (b.y0 + b.y1) / 2 + cp.dy;
      gizmo.style.left = `${this._clamp(cx - bw / 2, 0.01, 0.96 - bw) * 100}%`;
      gizmo.style.top = `${this._clamp(cy - bh / 2, 0.01, 0.96 - bh) * 100}%`;
      gizmo.style.width = `${bw * 100}%`;
      gizmo.style.height = `${bh * 100}%`;
      label.textContent = this.state.selectedCopyCode === "none" ? "艺术字（当前为无字模式）" : "艺术字 · 拖拽移动 / 拖动角点缩放";
      const xPct = 50 + cp.dx * 100;
      const yPct = 50 + cp.dy * 100;
      const sPct = Math.round(cp.scale * 100);
      rx.value = this._clamp(xPct, 0, 100).toFixed(1);
      ry.value = this._clamp(yPct, 0, 100).toFixed(1);
      rs.value = this._clamp(sPct, 50, 170);
      vx.textContent = `${cp.dx >= 0 ? "+" : ""}${(cp.dx * 100).toFixed(1)}%`;
      vy.textContent = `${cp.dy >= 0 ? "+" : ""}${(cp.dy * 100).toFixed(1)}%`;
      vs.textContent = `${sPct}%`;
    } else if (layer === "signature") {
      const sg = this.state.layout.signature;
      const sw = 0.12 * sg.scale;
      const sh = 0.075 * sg.scale;
      gizmo.style.left = `${this._clamp(sg.right - sw, 0.01, 0.96 - sw) * 100}%`;
      gizmo.style.top = `${this._clamp(sg.top, 0.01, 0.96 - sh) * 100}%`;
      gizmo.style.width = `${sw * 100}%`;
      gizmo.style.height = `${sh * 100}%`;
      label.textContent = "艺术签名 · 拖拽移动 / 拖动角点缩放";
      const sPct = Math.round(sg.scale * 100);
      rx.value = (sg.right * 100).toFixed(1);
      ry.value = (sg.top * 100).toFixed(1);
      rs.value = this._clamp(sPct, 50, 170);
      vx.textContent = `${(sg.right * 100).toFixed(1)}%`;
      vy.textContent = `${(sg.top * 100).toFixed(1)}%`;
      vs.textContent = `${sPct}%`;
    }
  },

  openPrimaryPreviewModal() {
    const pid = this.state.selectedPhotoIds[0];
    const photo = pid ? this.state.photos.find((p) => p.id === pid) : null;
    if (!photo) {
      showToast("请先上传或选择 ① 主照片后再查看主片预览");
      return;
    }
    const cfg = this.state.frameConfig;
    const borderPx = Math.max(6, Math.round((cfg.border_ratio || 0.018) * 600));
    const matHex = this._deriveMatHex(cfg.color || "#D6C6B0");
    openModal(
      `主片高清预览 · ${photo.original_name}`,
      `<div class="primary-modal-grid">
        <div class="primary-modal-box">
          <div class="mini-label" style="margin-bottom:8px;">原片高清全图（${photo.width} × ${photo.height} px）</div>
          <img src="${photo.image_url}" alt="${escHtml(photo.original_name)}" />
        </div>
        <div class="primary-modal-box">
          <div class="mini-label" style="margin-bottom:8px;">当前画框装裱示意（色系 ${escHtml(cfg.color || "#D6C6B0")} · 框条 ${Math.round((cfg.border_ratio || 0.018) * 1000)}px）</div>
          <div class="primary-modal-frame-demo tex-${escHtml(cfg.texture || "matte")}" style="background:${escHtml(cfg.color || "#D6C6B0")}; padding:${borderPx}px;">
            <div class="mat" style="background:${matHex};">
              <img src="${photo.image_url}" alt="入框预览" />
            </div>
          </div>
          <p class="muted" style="font-size:12px;margin-top:10px;">提交生成后将按此比例无裁切完整装入主相框。</p>
        </div>
      </div>`
    );
  },

  /* ==================== Signature ==================== */
  bindSignature() {
    document.getElementById("signatureModes")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-sig-mode]");
      if (!btn) return;
      this.setSignatureMode(btn.dataset.sigMode);
    });
    document.getElementById("signatureInput")?.addEventListener("input", () => {
      this.renderSignatureFonts();
      this.updatePreview();
    });

    const zone = document.getElementById("signatureDropzone");
    const input = document.getElementById("signatureFileInput");
    if (zone && input) {
      zone.addEventListener("click", () => {
        if (!this.state.signatureUpload) input.click();
      });
      zone.addEventListener("dragover", (e) => {
        e.preventDefault();
        zone.classList.add("dragover");
      });
      zone.addEventListener("dragleave", () => zone.classList.remove("dragover"));
      zone.addEventListener("drop", (e) => {
        e.preventDefault();
        zone.classList.remove("dragover");
        const file = e.dataTransfer.files?.[0];
        if (file) this.uploadSignature(file);
      });
      input.addEventListener("change", (e) => {
        const file = e.target.files?.[0];
        input.value = "";
        if (file) this.uploadSignature(file);
      });
    }
    document.getElementById("btnReplaceSignature")?.addEventListener("click", () => input?.click());
    document.getElementById("btnRemoveSignature")?.addEventListener("click", () => {
      this.state.signatureUpload = null;
      this.renderSignatureUpload();
      this.updatePreview();
      showToast("已移除本人签名图片");
    });
  },

  setSignatureMode(mode) {
    this.state.signatureMode = mode;
    document.querySelectorAll("#signatureModes [data-sig-mode]").forEach((b) => {
      b.classList.toggle("active", b.dataset.sigMode === mode);
    });
    document.getElementById("sigPanelFont")?.classList.toggle("hidden", mode !== "font");
    document.getElementById("sigPanelUpload")?.classList.toggle("hidden", mode !== "upload");
    document.getElementById("sigPanelNone")?.classList.toggle("hidden", mode !== "none");
    this.updatePreview();
  },

  async loadSignatureFonts() {
    try {
      const res = await API.get("/api/signature-fonts");
      this.state.signatureFonts = res.items || [];
      if (this.state.signatureFonts.length && !this.state.signatureFonts.some((f) => f.id === this.state.signatureFont)) {
        this.state.signatureFont = this.state.signatureFonts[0].id;
      }
      this.injectSignatureFontFaces();
      this.renderSignatureFonts();
      this.updatePreview();
    } catch (err) {
      console.error("loadSignatureFonts failed:", err);
    }
  },

  injectSignatureFontFaces() {
    if (document.getElementById("sigFontFaceStyle")) return;
    const rules = this.state.signatureFonts
      .map((f) => `@font-face { font-family: '${f.family}'; src: url('${f.url}') format('truetype'); font-display: swap; }`)
      .join("\n");
    const st = document.createElement("style");
    st.id = "sigFontFaceStyle";
    st.textContent = rules;
    document.head.appendChild(st);
  },

  renderSignatureFonts() {
    const grid = document.getElementById("signatureFontGrid");
    if (!grid) return;
    const typed = (document.getElementById("signatureInput")?.value || "").trim();
    const text = typed || "洛奇";
    const hint = document.getElementById("sigPreviewHint");
    if (hint) hint.textContent = typed ? `· 预览：${typed}` : "· 示例：洛奇";
    grid.innerHTML = this.state.signatureFonts
      .map(
        (f) => `<div class="sig-font-card ${f.id === this.state.signatureFont ? "selected" : ""}" data-sig-font="${escHtml(f.id)}">
          <div class="sig-font-preview" style="font-family:'${escHtml(f.family)}', cursive">${escHtml(text)}</div>
          <div class="sig-font-name">${escHtml(f.name)}</div>
          <div class="sig-font-desc">${escHtml(f.desc || "")}</div>
        </div>`
      )
      .join("");
    grid.querySelectorAll(".sig-font-preview").forEach((el) => {
      let size = 30;
      while (el.scrollWidth > el.clientWidth && size > 14) {
        size -= 2;
        el.style.fontSize = size + "px";
      }
    });
    grid.querySelectorAll("[data-sig-font]").forEach((el) => {
      el.addEventListener("click", () => {
        this.state.signatureFont = el.dataset.sigFont;
        grid.querySelectorAll("[data-sig-font]").forEach((c) => c.classList.toggle("selected", c === el));
        this.updatePreview();
      });
    });
  },

  async uploadSignature(file) {
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await API.request("/api/signatures", { method: "POST", body: fd });
      this.state.signatureUpload = res.item;
      this.renderSignatureUpload();
      this.updatePreview();
      showToast("本人签名已上传，笔迹已提取");
    } catch (err) {
      showToast(`签名上传失败：${err.message}`);
    }
  },

  renderSignatureUpload() {
    const item = this.state.signatureUpload;
    const zone = document.getElementById("signatureDropzone");
    document.getElementById("signatureUploadEmpty")?.classList.toggle("hidden", !!item);
    document.getElementById("signatureUploadFilled")?.classList.toggle("hidden", !item);
    document.getElementById("signatureUploadActions")?.classList.toggle("hidden", !item);
    zone?.classList.toggle("filled", !!item);
    if (item) {
      const img = document.getElementById("signaturePreviewImg");
      if (img) img.src = `${item.preview_url}?t=${Date.now()}`;
      const name = document.getElementById("signatureUploadName");
      if (name) name.textContent = item.original_name || "本人签名";
    }
  },

  /* ==================== Photo Slots & Library ==================== */
  bindPhotoSlots() {
    const bindSlot = (slotIndex, inputId, slotId) => {
      const slot = document.getElementById(slotId);
      const input = document.getElementById(inputId);
      if (!slot || !input) return;

      const openPicker = () => input.click();
      slot.querySelector(".slot-body")?.addEventListener("click", (e) => {
        if (e.target.closest("[data-replace-slot],[data-clear-slot]")) return;
        if (slotIndex === 0 && this.state.selectedPhotoIds[0]) {
          this.openPrimaryPreviewModal();
          return;
        }
        openPicker();
      });
      slot.addEventListener("dragover", (e) => {
        e.preventDefault();
        slot.classList.add("dragover");
      });
      slot.addEventListener("dragleave", () => slot.classList.remove("dragover"));
      slot.addEventListener("drop", (e) => {
        e.preventDefault();
        slot.classList.remove("dragover");
        const file = e.dataTransfer.files?.[0];
        if (file) this.uploadIntoSlot(slotIndex, file);
      });
      input.addEventListener("change", (e) => {
        const file = e.target.files?.[0];
        if (file) this.uploadIntoSlot(slotIndex, file);
        input.value = "";
      });
    };

    bindSlot(0, "photoFileInputPrimary", "slotPrimary");
    bindSlot(1, "photoFileInputSecondary", "slotSecondary");

    document.getElementById("photoSlots")?.addEventListener("click", (e) => {
      const replaceBtn = e.target.closest("[data-replace-slot]");
      const clearBtn = e.target.closest("[data-clear-slot]");
      if (replaceBtn) {
        e.stopPropagation();
        const idx = Number(replaceBtn.dataset.replaceSlot);
        document.getElementById(idx === 0 ? "photoFileInputPrimary" : "photoFileInputSecondary")?.click();
      }
      if (clearBtn) {
        e.stopPropagation();
        const idx = Number(clearBtn.dataset.clearSlot);
        this.state.selectedPhotoIds[idx] = null;
        this.renderPhotos();
        this.updatePreview();
      }
    });
  },

  async loadCatalogAndMeta() {
    const [stylesRes, copiesRes, presetsRes, provRes, tplRes] = await Promise.all([
      API.get("/api/catalog/styles"),
      API.get("/api/catalog/copies"),
      API.get("/api/catalog/presets"),
      API.get("/api/providers"),
      API.get("/api/prompt-templates?enabled_only=1"),
    ]);
    this.state.styles = stylesRes.items || [];
    this.state.copies = copiesRes.items || [];
    this.state.presets = presetsRes.aspect_presets || [];
    this.state.providers = (provRes.items || []).filter((p) => p.is_enabled);
    this.state.templates = tplRes.items || [];

    this.renderStyles();
    this.renderCopies();
    this.renderSelects();
  },

  renderSelects() {
    const aspectSel = document.getElementById("aspectPresetSelect");
    aspectSel.innerHTML = this.state.presets
      .map((p) => `<option value="${escHtml(p.id)}" ${p.id === "2:1" ? "selected" : ""}>${escHtml(p.label)} · ${p.width}×${p.height}</option>`)
      .join("");

    const provSel = document.getElementById("providerSelect");
    provSel.innerHTML = this.state.providers.length
      ? this.state.providers
          .map((p) => `<option value="${escHtml(p.id)}" ${p.is_default ? "selected" : ""}>${escHtml(p.name)}${p.is_default ? " [默认]" : ""}</option>`)
          .join("")
      : '<option value="">暂无可用接口，请先到后台启用</option>';

    const tplSel = document.getElementById("templateSelect");
    tplSel.innerHTML = this.state.templates
      .map((t) => `<option value="${escHtml(t.id)}" ${t.is_default ? "selected" : ""}>${escHtml(t.name)}</option>`)
      .join("");
  },

  async uploadIntoSlot(slotIndex, file) {
    try {
      const res = await API.uploadPhoto(file);
      this.state.selectedPhotoIds[slotIndex] = res.item.id;
      showToast(slotIndex === 0 ? "主照片已就绪（相框内）" : "辅助照片已就绪（相框外）");
      await this.loadPhotos();
      this.updatePreview();
    } catch (err) {
      showToast(`上传失败：${err.message}`);
    }
  },

  async loadPhotos() {
    const res = await API.get("/api/photos");
    this.state.photos = res.items || [];
    this.state.selectedPhotoIds = this.state.selectedPhotoIds.map((id) =>
      id && this.state.photos.some((p) => p.id === id) ? id : null
    );
    this.renderPhotos();
    this.updatePreview();
  },

  renderSlot(slotIndex) {
    const id = this.state.selectedPhotoIds[slotIndex];
    const body = document.getElementById(slotIndex === 0 ? "slotPrimaryBody" : "slotSecondaryBody");
    const actions = document.getElementById(slotIndex === 0 ? "slotPrimaryActions" : "slotSecondaryActions");
    const slot = document.getElementById(slotIndex === 0 ? "slotPrimary" : "slotSecondary");
    if (!body || !actions || !slot) return;
    const photo = id ? this.state.photos.find((p) => p.id === id) : null;
    if (photo) {
      body.innerHTML = `<img class="slot-preview" src="${photo.thumb_url}" alt="${escHtml(photo.original_name)}" title="${slotIndex === 0 ? "点击放大查看主片与入框效果" : escHtml(photo.original_name)}" /><div class="slot-name" title="${escHtml(photo.original_name)}">${escHtml(photo.original_name)}</div>`;
      actions.classList.remove("hidden");
      slot.classList.add("filled");
    } else {
      body.innerHTML =
        slotIndex === 0
          ? `<div class="slot-empty"><div class="upload-icon">＋</div><strong>点击或拖入主照片</strong><p class="muted">将装入相框内展示</p></div>`
          : `<div class="slot-empty"><div class="upload-icon">＋</div><strong>点击或拖入辅助照片</strong><p class="muted">将抠图为框外全身人物</p></div>`;
      actions.classList.add("hidden");
      slot.classList.remove("filled");
    }
  },

  renderPhotos() {
    const filled = this.filledPhotoIds();
    document.getElementById("selectedPhotoHint").textContent = `已选 ${filled.length} / 2 张`;
    this.renderSlot(0);
    this.renderSlot(1);

    const grid = document.getElementById("photoLibraryGrid");
    if (!this.state.photos.length) {
      grid.innerHTML = '<div class="empty-state">素材库为空，请先上传客片</div>';
      return;
    }

    grid.innerHTML = this.state.photos
      .map((p) => {
        const orderIdx = this.state.selectedPhotoIds.indexOf(p.id);
        const selected = orderIdx >= 0;
        const label = orderIdx === 0 ? "主" : orderIdx === 1 ? "辅" : "";
        return `<div class="photo-item ${selected ? "selected" : ""}" data-photo-id="${p.id}">
          ${selected ? `<span class="order-badge">${label}</span>` : ""}
          <button class="del-mini" data-del-photo="${p.id}" title="删除素材">×</button>
          <img src="${p.thumb_url}" alt="${escHtml(p.original_name)}" />
          <div class="photo-meta" title="${escHtml(p.original_name)}">${escHtml(p.original_name)}</div>
        </div>`;
      })
      .join("");

    grid.querySelectorAll(".photo-item").forEach((el) => {
      el.addEventListener("click", async (e) => {
        const delBtn = e.target.closest("[data-del-photo]");
        if (delBtn) {
          e.stopPropagation();
          const pid = delBtn.dataset.delPhoto;
          await API.del(`/api/photos/${pid}`);
          showToast("已删除素材");
          await this.loadPhotos();
          return;
        }
        const pid = el.dataset.photoId;
        const existing = this.state.selectedPhotoIds.indexOf(pid);
        if (existing >= 0) {
          this.state.selectedPhotoIds[existing] = null;
        } else if (!this.state.selectedPhotoIds[0]) {
          this.state.selectedPhotoIds[0] = pid;
        } else if (!this.state.selectedPhotoIds[1]) {
          this.state.selectedPhotoIds[1] = pid;
        } else {
          this.state.selectedPhotoIds[1] = pid;
        }
        this.renderPhotos();
        this.updatePreview();
      });
    });
  },

  renderStyles() {
    const grid = document.getElementById("stylesGrid");
    const cur = this.state.styles.find((s) => s.code === this.state.selectedStyleCode);
    document.getElementById("selectedStyleLabel").textContent = cur ? `${cur.code}-${cur.name}` : "未选择";

    grid.innerHTML = this.state.styles
      .map((s) => `<div class="catalog-card ${s.code === this.state.selectedStyleCode ? "selected" : ""}" data-style-code="${s.code}">
        <img src="${s.thumb_url}" alt="${escHtml(s.name)}" />
        <div class="cap">
          <div class="cap-title">${s.code} · ${escHtml(s.name)}</div>
          <div class="cap-sub">${escHtml(s.spec || "")}</div>
        </div>
      </div>`)
      .join("");

    grid.querySelectorAll("[data-style-code]").forEach((el) => {
      el.addEventListener("click", () => {
        this.state.selectedStyleCode = el.dataset.styleCode;
        this.renderStyles();
        this.updatePreview();
      });
    });
  },

  renderCopies() {
    const grid = document.getElementById("copiesGrid");
    const cur = this.state.copies.find((c) => c.code === this.state.selectedCopyCode);
    document.getElementById("selectedCopyLabel").textContent =
      this.state.selectedCopyCode === "none" ? "无字模式" : cur ? `${cur.code} · ${cur.name}` : "未选择";

    const noneCard = `<div class="catalog-card ${this.state.selectedCopyCode === "none" ? "selected" : ""}" data-copy-code="none">
        <div class="no-copy-thumb">无字模式</div>
        <div class="cap"><div class="cap-title">无字模式</div><div class="cap-sub">不排文案与签名原稿</div></div>
      </div>`;

    grid.innerHTML =
      noneCard +
      this.state.copies
        .map((c) => `<div class="catalog-card ${c.code === this.state.selectedCopyCode ? "selected" : ""}" data-copy-code="${c.code}">
          <img src="${c.thumb_url}" alt="${escHtml(c.name)}" />
          <div class="cap">
            <div class="cap-title">${c.code} · ${escHtml(c.name)}</div>
            <div class="cap-sub">推荐墙号：${(c.recommended_walls || []).join("、") || "自由搭配"}</div>
          </div>
        </div>`)
        .join("");

    grid.querySelectorAll("[data-copy-code]").forEach((el) => {
      el.addEventListener("click", () => {
        this.state.selectedCopyCode = el.dataset.copyCode;
        this.renderCopies();
        this.updatePreview();
      });
    });
  },

  /* ==================== Task Submit & Polling ==================== */
  async submitTask() {
    const photoIds = this.filledPhotoIds();
    if (!photoIds.length) {
      showToast("请先上传并选择至少 1 张客片");
      return;
    }
    const payload = {
      photo_ids: photoIds,
      style_code: this.state.selectedStyleCode,
      copy_code: this.state.selectedCopyCode,
      aspect_ratio: document.getElementById("aspectPresetSelect").value,
      output_width: Number(document.getElementById("outputWidthInput").value) || 2000,
      output_height: Number(document.getElementById("outputHeightInput").value) || 1000,
      count: this.state.count,
      provider_id: document.getElementById("providerSelect").value,
      prompt_template_id: document.getElementById("templateSelect").value,
      custom_notes: document.getElementById("customNotesInput").value.trim(),
      signature_text: (document.getElementById("signatureInput")?.value || "").trim(),
      signature_mode: this.state.signatureMode,
      signature_font: this.state.signatureFont,
      signature_photo_id: this.state.signatureUpload ? this.state.signatureUpload.id : "",
      frame_config: { ...this.state.frameConfig },
      layout_overrides: this.state.layoutDirty ? this.state.layout : {},
    };
    if (payload.signature_mode === "upload" && !payload.signature_photo_id) {
      showToast("请先上传本人手写签名图片，或改选其他签名方式");
      return;
    }
    if (payload.signature_mode !== "font") payload.signature_text = payload.signature_mode === "upload" ? payload.signature_text : "";
    const btn = document.getElementById("btnSubmitTask");
    btn.disabled = true;
    try {
      await API.post("/api/tasks", payload);
      showToast("生成任务已创建，正在后台执行...");
      await this.loadTasks();
      this.startPolling();
    } catch (err) {
      showToast(`提交失败：${err.message}`);
    } finally {
      btn.disabled = false;
    }
  },

  startPolling() {
    if (this.state.pollTimer) return;
    this.state.pollTimer = setInterval(() => this.loadTasks(), 1200);
  },

  stopPolling() {
    if (this.state.pollTimer) {
      clearInterval(this.state.pollTimer);
      this.state.pollTimer = null;
    }
  },

  async loadTasks() {
    const res = await API.get("/api/tasks?limit=8");
    const tasks = res.items || [];
    const hasActive = tasks.some((t) => ["pending", "running", "post_processing"].includes(t.status));
    if (hasActive) {
      this.startPolling();
    } else {
      this.stopPolling();
      Gallery.load();
    }

    const wrap = document.getElementById("liveTasksList");
    if (!tasks.length) {
      wrap.innerHTML = '<div class="empty-state">暂无生成任务</div>';
      return;
    }

    wrap.innerHTML = tasks
      .map((t) => {
        const active = ["pending", "running", "post_processing"].includes(t.status);
        const thumbs = (t.assets || [])
          .map((a) => `<img src="${a.thumb_url}" alt="" data-jump-gallery="1" title="点击前往作品墙查看" />`)
          .join("");
        return `<div class="task-item">
          <div class="task-top">
            <strong>${t.style_code}-${escHtml(t.style_name)}</strong>
            <span class="status-chip st-${t.status}">${STATUS_LABELS[t.status] || t.status}</span>
          </div>
          <div class="progress-bar"><div class="progress-fill" style="width:${t.progress}%"></div></div>
          <div class="task-meta">
            <span>${t.completed_count}/${t.count} 张 · ${t.aspect_ratio}</span>
            <span>${t.duration_ms ? (t.duration_ms / 1000).toFixed(1) + "s" : t.progress + "%"}</span>
          </div>
          ${t.error_message ? `<div class="task-err">[${escHtml(t.error_code)}] ${escHtml(t.error_message)}</div>` : ""}
          ${thumbs ? `<div class="task-thumbs">${thumbs}</div>` : ""}
          <div class="inline-actions mt-8">
            ${active ? `<button class="btn btn-ghost btn-sm" data-cancel-task="${t.id}">取消</button>` : ""}
            ${t.status === "failed" || t.status === "canceled" ? `<button class="btn btn-ghost btn-sm" data-retry-task="${t.id}">重试</button>` : ""}
            ${t.status === "succeeded" ? `<button class="btn btn-ghost btn-sm" data-jump-gallery="1">去作品墙管理</button>` : ""}
          </div>
        </div>`;
      })
      .join("");

    wrap.querySelectorAll("[data-cancel-task]").forEach((b) =>
      b.addEventListener("click", async () => {
        await API.post(`/api/tasks/${b.dataset.cancelTask}/cancel`);
        showToast("已发送取消指令");
        this.loadTasks();
      })
    );
    wrap.querySelectorAll("[data-retry-task]").forEach((b) =>
      b.addEventListener("click", async () => {
        await API.post(`/api/tasks/${b.dataset.retryTask}/retry`);
        showToast("已重新提交任务");
        this.loadTasks();
        this.startPolling();
      })
    );
    wrap.querySelectorAll("[data-jump-gallery]").forEach((b) =>
      b.addEventListener("click", () => App.switchTab("gallery"))
    );
  },

  prefillFromGallery(item) {
    this.state.selectedStyleCode = item.style_code || "16";
    this.state.selectedCopyCode = item.copy_code || "none";
    if (item.source_photo_id) {
      this.state.selectedPhotoIds = [item.source_photo_id, null];
    }
    this.renderStyles();
    this.renderCopies();
    this.renderPhotos();
    this.updatePreview();
    App.switchTab("workspace");
    showToast("已载入该作品的风格与参数，可直接点击生成");
  },
};
