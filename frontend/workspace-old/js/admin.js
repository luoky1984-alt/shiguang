const Admin = {
  providers: [],
  templates: [],

  init() {
    document.getElementById("adminSubNav").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-subtab]");
      if (!btn) return;
      document.querySelectorAll("#adminSubNav .sub-tab").forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".admin-panel").forEach((p) => p.classList.toggle("active", p.id === `admin-${btn.dataset.subtab}`));
      if (btn.dataset.subtab === "tasks") this.loadTasks();
    });

    document.getElementById("btnNewProvider").addEventListener("click", () => this.openProviderForm(null));
    document.getElementById("btnNewTemplate").addEventListener("click", () => this.openTemplateForm(null));
    document.getElementById("btnRefreshAdminTasks").addEventListener("click", () => this.loadTasks());
    document.getElementById("adminTaskStatusFilter").addEventListener("change", () => this.loadTasks());
    document.getElementById("btnCleanupTasks").addEventListener("click", async () => {
      const res = await API.post("/api/tasks/cleanup");
      showToast(`已清理 ${res.removed} 条失败/取消任务`);
      this.loadTasks();
    });
  },

  async loadAll() {
    await Promise.all([this.loadProviders(), this.loadTemplates(), this.loadTasks()]);
  },

  async loadProviders() {
    const res = await API.get("/api/providers");
    this.providers = res.items || [];
    const wrap = document.getElementById("providersTableWrap");
    wrap.innerHTML = `<div class="table-wrap"><table>
      <thead><tr>
        <th>接口名称</th><th>协议类型</th><th>Base URL / 模型</th><th>API Key（脱敏）</th><th>流控</th><th>状态</th><th>操作</th>
      </tr></thead>
      <tbody>${this.providers
        .map(
          (p) => `<tr>
        <td><strong>${escHtml(p.name)}</strong>${p.is_default ? ' <span class="badge">默认</span>' : ""}</td>
        <td><code>${escHtml(p.protocol)}</code></td>
        <td><div>${escHtml(p.base_url || "-")}</div><div class="muted">Model: ${escHtml(p.model || "-")}</div></td>
        <td>${p.has_api_key ? `<code>${escHtml(p.api_key_masked)}</code>` : '<span class="muted">未设置</span>'}</td>
        <td>超时 ${p.timeout_sec}s / 重试 ${p.max_retries} / 并发 ${p.concurrency_limit}</td>
        <td>
          <span class="status-chip ${p.is_enabled ? "st-succeeded" : "st-canceled"}">${p.is_enabled ? "已启用" : "已停用"}</span>
          ${p.last_test_message ? `<div class="muted" style="font-size:11.5px;margin-top:4px">${escHtml(p.last_test_message)}</div>` : ""}
        </td>
        <td>
          <div class="inline-actions wrap">
            <button class="btn btn-ghost btn-sm" data-test-prov="${p.id}">连通性测试</button>
            <button class="btn btn-ghost btn-sm" data-edit-prov="${p.id}">编辑</button>
            ${p.id !== "prov_local_preview" ? `<button class="btn btn-danger btn-sm" data-del-prov="${p.id}">删除</button>` : ""}
          </div>
        </td>
      </tr>`
        )
        .join("")}</tbody>
    </table></div>`;

    wrap.querySelectorAll("[data-test-prov]").forEach((b) =>
      b.addEventListener("click", async () => {
        b.disabled = true;
        try {
          const res = await API.post(`/api/providers/${b.dataset.testProv}/test`);
          showToast(res.result.message);
          this.loadProviders();
        } catch (err) {
          showToast(`测试失败：${err.message}`);
        } finally {
          b.disabled = false;
        }
      })
    );
    wrap.querySelectorAll("[data-edit-prov]").forEach((b) =>
      b.addEventListener("click", () => {
        const p = this.providers.find((x) => x.id === b.dataset.editProv);
        if (p) this.openProviderForm(p);
      })
    );
    wrap.querySelectorAll("[data-del-prov]").forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm("确认删除该生图接口配置？")) return;
        await API.del(`/api/providers/${b.dataset.delProv}`);
        showToast("已删除接口配置");
        await this.loadProviders();
        await Workspace.loadCatalogAndMeta();
      })
    );
  },

  openProviderForm(prov) {
    const isEdit = Boolean(prov);
    const p = prov || {
      name: "",
      protocol: "openai_compatible",
      base_url: "https://api.openai.com/v1/images/generations",
      model: "gpt-image-1",
      response_path: "data.0.b64_json",
      timeout_sec: 90,
      max_retries: 2,
      concurrency_limit: 2,
      is_enabled: true,
      is_default: false,
    };
    openModal(
      isEdit ? `编辑接口：${p.name}` : "新增大模型生图接口",
      `<form id="provForm">
        <div class="two-col">
          <div class="form-group"><label>接口名称</label><input class="input" name="name" required value="${escHtml(p.name)}" /></div>
          <div class="form-group"><label>协议类型</label>
            <select class="input" name="protocol">
              <option value="local_preview" ${p.protocol === "local_preview" ? "selected" : ""}>local_preview（本地合成）</option>
              <option value="openai_compatible" ${p.protocol === "openai_compatible" ? "selected" : ""}>openai_compatible（OpenAI 兼容）</option>
              <option value="gemini_image" ${p.protocol === "gemini_image" ? "selected" : ""}>gemini_image（Gemini / Imagen）</option>
              <option value="custom_http" ${p.protocol === "custom_http" ? "selected" : ""}>custom_http（自定义 HTTP 网关）</option>
            </select>
          </div>
        </div>
        <div class="two-col">
          <div class="form-group"><label>Base URL</label><input class="input" name="base_url" value="${escHtml(p.base_url)}" /></div>
          <div class="form-group"><label>模型名称 (Model)</label><input class="input" name="model" value="${escHtml(p.model)}" /></div>
        </div>
        <div class="two-col">
          <div class="form-group">
            <label>API Key（${isEdit && p.has_api_key ? "留空表示保持原密钥：" + escHtml(p.api_key_masked) : "后端脱敏保存，不回传明文"}）</label>
            <input class="input" type="password" name="api_key" placeholder="sk-..." autocomplete="off" />
          </div>
          <div class="form-group"><label>响应图片字段路径</label><input class="input" name="response_path" value="${escHtml(p.response_path)}" /></div>
        </div>
        <div class="two-col">
          <div class="form-group"><label>超时（秒）</label><input class="input" type="number" name="timeout_sec" value="${p.timeout_sec}" /></div>
          <div class="form-group"><label>最大重试次数 / 并发上限</label>
            <div class="two-col">
              <input class="input" type="number" name="max_retries" min="0" max="5" value="${p.max_retries}" title="最大重试" />
              <input class="input" type="number" name="concurrency_limit" min="1" max="8" value="${p.concurrency_limit}" title="并发上限" />
            </div>
          </div>
        </div>
        <div class="inline-actions" style="margin:10px 0 16px">
          <label class="checkbox-inline"><input type="checkbox" name="is_enabled" ${p.is_enabled ? "checked" : ""} /> 启用</label>
          <label class="checkbox-inline"><input type="checkbox" name="is_default" ${p.is_default ? "checked" : ""} /> 设为默认引擎</label>
        </div>
        <button type="submit" class="btn btn-primary">保存配置</button>
      </form>`
    );

    document.getElementById("provForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const body = {
        name: fd.get("name"),
        protocol: fd.get("protocol"),
        base_url: fd.get("base_url"),
        model: fd.get("model"),
        api_key: fd.get("api_key"),
        response_path: fd.get("response_path"),
        timeout_sec: Number(fd.get("timeout_sec")),
        max_retries: Number(fd.get("max_retries")),
        concurrency_limit: Number(fd.get("concurrency_limit")),
        is_enabled: fd.get("is_enabled") === "on",
        is_default: fd.get("is_default") === "on",
      };
      try {
        if (isEdit) {
          await API.put(`/api/providers/${p.id}`, body);
        } else {
          await API.post("/api/providers", body);
        }
        closeModal();
        showToast("生图接口配置已保存");
        await this.loadProviders();
        await Workspace.loadCatalogAndMeta();
      } catch (err) {
        showToast(`保存失败：${err.message}`);
      }
    });
  },

  async loadTemplates() {
    const res = await API.get("/api/prompt-templates");
    this.templates = res.items || [];
    const wrap = document.getElementById("templatesTableWrap");
    wrap.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>模板名称</th><th>分类</th><th>变量占位符</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>${this.templates
        .map(
          (t) => `<tr>
        <td>
          <strong>${escHtml(t.name)}</strong>${t.is_default ? ' <span class="badge">默认</span>' : ""}${t.is_system ? ' <span class="badge">V4.2预置</span>' : ""}
          <div class="muted">${escHtml(t.description)}</div>
        </td>
        <td><code>${escHtml(t.category)}</code></td>
        <td>${(t.variables || []).map((v) => `<code>{{${escHtml(v)}}}</code>`).join(" ")}</td>
        <td><span class="status-chip ${t.is_enabled ? "st-succeeded" : "st-canceled"}">${t.is_enabled ? "启用" : "停用"}</span></td>
        <td>
          <div class="inline-actions wrap">
            <button class="btn btn-ghost btn-sm" data-render-tpl="${t.id}">渲染预览</button>
            <button class="btn btn-ghost btn-sm" data-edit-tpl="${t.id}">编辑</button>
            ${!t.is_system ? `<button class="btn btn-danger btn-sm" data-del-tpl="${t.id}">删除</button>` : ""}
          </div>
        </td>
      </tr>`
        )
        .join("")}</tbody>
    </table></div>`;

    wrap.querySelectorAll("[data-render-tpl]").forEach((b) =>
      b.addEventListener("click", async () => {
        const res = await API.post("/api/prompt-templates/render", {
          template_id: b.dataset.renderTpl,
          variables: {
            style_name: "16-暖棕弧墙",
            wall_spec: "暖棕弧墙 · 经典右侧斜光弧墙",
            copy_text: "09 · 家的样子",
            aspect_ratio: "2:1",
            size: "2000×1000",
            custom_notes: "一家三口正面合影，温暖自然光影",
          },
        });
        openModal("提示词变量渲染预览", `<pre class="prompt-pre">${escHtml(res.rendered)}</pre>`);
      })
    );
    wrap.querySelectorAll("[data-edit-tpl]").forEach((b) =>
      b.addEventListener("click", () => {
        const t = this.templates.find((x) => x.id === b.dataset.editTpl);
        if (t) this.openTemplateForm(t);
      })
    );
    wrap.querySelectorAll("[data-del-tpl]").forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm("确认删除该自定义模板？")) return;
        await API.del(`/api/prompt-templates/${b.dataset.delTpl}`);
        showToast("已删除模板");
        await this.loadTemplates();
        await Workspace.loadCatalogAndMeta();
      })
    );
  },

  openTemplateForm(tpl) {
    const isEdit = Boolean(tpl);
    const t = tpl || {
      name: "",
      category: "custom",
      description: "",
      template_body: "光影墙风格：{{style_name}}（{{wall_spec}}）\n文案：{{copy_text}}\n画幅：{{aspect_ratio}}（{{size}}）\n要求：{{custom_notes}}",
      is_enabled: true,
      is_default: false,
    };
    openModal(
      isEdit ? `编辑提示词模板：${t.name}` : "新建提示词模板",
      `<form id="tplForm">
        <div class="two-col">
          <div class="form-group"><label>模板名称</label><input class="input" name="name" required value="${escHtml(t.name)}" /></div>
          <div class="form-group"><label>分类标识</label><input class="input" name="category" value="${escHtml(t.category)}" /></div>
        </div>
        <div class="form-group"><label>用途说明</label><input class="input" name="description" value="${escHtml(t.description)}" /></div>
        <div class="form-group">
          <label>提示词正文（可用变量：<code>{{style_name}}</code> <code>{{wall_spec}}</code> <code>{{copy_text}}</code> <code>{{aspect_ratio}}</code> <code>{{size}}</code> <code>{{custom_notes}}</code>）</label>
          <textarea class="input" name="template_body" rows="10" required>${escHtml(t.template_body)}</textarea>
        </div>
        <div class="inline-actions" style="margin:10px 0 16px">
          <label class="checkbox-inline"><input type="checkbox" name="is_enabled" ${t.is_enabled ? "checked" : ""} /> 启用</label>
          <label class="checkbox-inline"><input type="checkbox" name="is_default" ${t.is_default ? "checked" : ""} /> 设为默认模板</label>
        </div>
        <button type="submit" class="btn btn-primary">保存模板</button>
      </form>`
    );

    document.getElementById("tplForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const body = {
        name: fd.get("name"),
        category: fd.get("category"),
        description: fd.get("description"),
        template_body: fd.get("template_body"),
        is_enabled: fd.get("is_enabled") === "on",
        is_default: fd.get("is_default") === "on",
      };
      try {
        if (isEdit) {
          await API.put(`/api/prompt-templates/${t.id}`, body);
        } else {
          await API.post("/api/prompt-templates", body);
        }
        closeModal();
        showToast("提示词模板已保存");
        await this.loadTemplates();
        await Workspace.loadCatalogAndMeta();
      } catch (err) {
        showToast(`保存失败：${err.message}`);
      }
    });
  },

  async loadTasks() {
    const st = document.getElementById("adminTaskStatusFilter").value;
    const res = await API.get(`/api/tasks?limit=60&status=${encodeURIComponent(st)}`);
    const tasks = res.items || [];
    const wrap = document.getElementById("adminTasksTableWrap");
    if (!tasks.length) {
      wrap.innerHTML = '<div class="empty-state">暂无匹配的任务记录</div>';
      return;
    }
    wrap.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>任务 ID / 时间</th><th>参数配置</th><th>引擎</th><th>进度与状态</th><th>异常信息</th><th>操作</th></tr></thead>
      <tbody>${tasks
        .map(
          (t) => `<tr>
        <td><code>${t.id}</code><div class="muted">${escHtml(t.created_at)}</div></td>
        <td>${t.style_code}-${escHtml(t.style_name)} · ${escHtml(t.copy_name)}<div class="muted">${t.aspect_ratio} (${t.output_width}×${t.output_height}) × ${t.count}张</div></td>
        <td>${escHtml(t.provider_name)}</td>
        <td><span class="status-chip st-${t.status}">${STATUS_LABELS[t.status] || t.status}</span> <span class="muted">${t.progress}%</span></td>
        <td>${t.error_code ? `<code>${escHtml(t.error_code)}</code> ${escHtml(t.error_message)}` : '<span class="muted">-</span>'}</td>
        <td>
          <div class="inline-actions">
            ${t.status === "failed" || t.status === "canceled" ? `<button class="btn btn-ghost btn-sm" data-admin-retry="${t.id}">重试</button>` : ""}
            <button class="btn btn-danger btn-sm" data-admin-del="${t.id}">删除</button>
          </div>
        </td>
      </tr>`
        )
        .join("")}</tbody>
    </table></div>`;

    wrap.querySelectorAll("[data-admin-retry]").forEach((b) =>
      b.addEventListener("click", async () => {
        await API.post(`/api/tasks/${b.dataset.adminRetry}/retry`);
        showToast("已重新提交任务");
        this.loadTasks();
      })
    );
    wrap.querySelectorAll("[data-admin-del]").forEach((b) =>
      b.addEventListener("click", async () => {
        await API.del(`/api/tasks/${b.dataset.adminDel}`);
        showToast("已删除任务记录");
        this.loadTasks();
      })
    );
  },
};
