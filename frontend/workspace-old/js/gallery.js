const Gallery = {
  items: [],

  init() {
    document.getElementById("btnRefreshGallery").addEventListener("click", () => this.load());
    document.getElementById("gallerySearch").addEventListener("input", () => this.load());
    document.getElementById("galleryStyleFilter").addEventListener("change", () => this.load());
    document.getElementById("galleryFavOnly").addEventListener("change", () => this.load());
  },

  populateStyleFilter(styles) {
    const sel = document.getElementById("galleryStyleFilter");
    sel.innerHTML =
      '<option value="">全部光影墙风格</option>' +
      (styles || []).map((s) => `<option value="${s.code}">${s.code}-${escHtml(s.name)}</option>`).join("");
  },

  async load() {
    const q = encodeURIComponent(document.getElementById("gallerySearch").value.trim());
    const style = encodeURIComponent(document.getElementById("galleryStyleFilter").value);
    const fav = document.getElementById("galleryFavOnly").checked ? "1" : "0";
    const res = await API.get(`/api/gallery?q=${q}&style_code=${style}&favorite=${fav}`);
    this.items = res.items || [];
    document.getElementById("navGalleryCount").textContent = this.items.length;
    this.render();
  },

  render() {
    const grid = document.getElementById("galleryGrid");
    if (!this.items.length) {
      grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1">作品墙暂无成片。请在「自动化工作台」上传照片并生成，结果会自动回写到这里。</div>';
      return;
    }

    grid.innerHTML = this.items
      .map((item) => `<div class="gallery-card">
        <div class="gallery-thumb-wrap" data-preview="${item.id}">
          <img src="${item.thumb_url}" loading="lazy" alt="${escHtml(item.title)}" />
          <button class="fav-btn ${item.is_favorite ? "active" : ""}" data-fav="${item.id}" title="设为精选">
            ${item.is_favorite ? "★" : "☆"}
          </button>
        </div>
        <div class="gallery-body">
          <div class="gallery-title">${escHtml(item.title)}</div>
          <div class="gallery-info">${item.aspect_ratio} · ${item.width}×${item.height} · ${escHtml(item.provider_name)}</div>
          <div class="gallery-info">${escHtml(item.created_at)}</div>
          <div class="gallery-actions">
            <button class="btn btn-ghost btn-sm" data-preview="${item.id}">对比预览</button>
            <a class="btn btn-ghost btn-sm" href="${item.download_url}">下载</a>
            <button class="btn btn-ghost btn-sm" data-regen="${item.id}">同参重做</button>
            <button class="btn btn-danger btn-sm" data-del="${item.id}">删除</button>
          </div>
        </div>
      </div>`)
      .join("");

    grid.querySelectorAll("[data-preview]").forEach((el) =>
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-fav]")) return;
        const item = this.items.find((x) => x.id === el.dataset.preview);
        if (item) this.openPreview(item);
      })
    );
    grid.querySelectorAll("[data-fav]").forEach((el) =>
      el.addEventListener("click", async (e) => {
        e.stopPropagation();
        const item = this.items.find((x) => x.id === el.dataset.fav);
        if (!item) return;
        await API.patch(`/api/gallery/${item.id}`, { is_favorite: !item.is_favorite });
        showToast(item.is_favorite ? "已取消精选" : "已设为精选作品");
        this.load();
      })
    );
    grid.querySelectorAll("[data-regen]").forEach((el) =>
      el.addEventListener("click", () => {
        const item = this.items.find((x) => x.id === el.dataset.regen);
        if (item) Workspace.prefillFromGallery(item);
      })
    );
    grid.querySelectorAll("[data-del]").forEach((el) =>
      el.addEventListener("click", async () => {
        if (!confirm("确认从作品墙删除该成片及其磁盘文件？")) return;
        await API.del(`/api/gallery/${el.dataset.del}`);
        showToast("已删除作品");
        this.load();
      })
    );
  },

  openPreview(item) {
    const compareHtml = item.source_photo_url
      ? `<div class="compare-grid">
          <div>
            <div class="mini-label">原始客片</div>
            <img src="${item.source_photo_url}" alt="原始客片" />
          </div>
          <div>
            <div class="mini-label">生成光影墙成片（${item.width}×${item.height}）</div>
            <img src="${item.image_url}" alt="生成成片" />
          </div>
        </div>`
      : `<img src="${item.image_url}" style="width:100%;border-radius:8px;max-height:520px;object-fit:contain;background:#1d1a18" />`;

    openModal(
      item.title,
      `${compareHtml}
      <div class="inline-actions mt-8" style="justify-content:space-between;flex-wrap:wrap">
        <span class="muted">引擎：${escHtml(item.provider_name)} · 生成时间：${escHtml(item.created_at)}</span>
        <a class="btn btn-primary btn-sm" href="${item.download_url}">下载高清 JPG</a>
      </div>
      <div class="sub-head">本次生成提示词快照</div>
      <pre class="prompt-pre">${escHtml(item.rendered_prompt || "无")}</pre>`
    );
  },
};
