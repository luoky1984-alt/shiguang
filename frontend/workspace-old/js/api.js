const API = {
  async request(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({ ok: false, message: "响应解析失败" }));
    if (!res.ok || data.ok === false) {
      throw new Error(data.message || `请求失败 (HTTP ${res.status})`);
    }
    return data;
  },
  get(url) { return this.request(url); },
  post(url, body) {
    return this.request(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  },
  put(url, body) {
    return this.request(url, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  },
  patch(url, body) {
    return this.request(url, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  },
  del(url) {
    return this.request(url, { method: "DELETE" });
  },
  async uploadPhoto(file) {
    const fd = new FormData();
    fd.append("file", file);
    return this.request("/api/photos", { method: "POST", body: fd });
  },
};

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.add("hidden"), 2800);
}

function openModal(title, html) {
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = html;
  document.getElementById("modalBackdrop").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modalBackdrop").classList.add("hidden");
}

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const STATUS_LABELS = {
  pending: "排队中",
  running: "生成中",
  post_processing: "后处理回写",
  succeeded: "已完成",
  failed: "失败",
  canceled: "已取消",
};
