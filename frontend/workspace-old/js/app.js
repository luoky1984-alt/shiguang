const App = {
  legacyLoaded: false,

  async init() {
    document.getElementById("mainNav").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-tab]");
      if (!btn) return;
      this.switchTab(btn.dataset.tab);
    });
    document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
    document.getElementById("modalBackdrop").addEventListener("click", (e) => {
      if (e.target.id === "modalBackdrop") closeModal();
    });

    Gallery.init();
    Admin.init();
    await Workspace.init();
    Gallery.populateStyleFilter(Workspace.state.styles);
    await Gallery.load();
  },

  switchTab(tab) {
    document.querySelectorAll("#mainNav .nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    if (tab === "gallery") {
      Gallery.load();
    } else if (tab === "admin") {
      Admin.loadAll();
    } else if (tab === "legacy" && !this.legacyLoaded) {
      const iframe = document.getElementById("legacyIframe");
      iframe.src = iframe.dataset.src;
      this.legacyLoaded = true;
    }
  },
};

document.addEventListener("DOMContentLoaded", () => App.init());
