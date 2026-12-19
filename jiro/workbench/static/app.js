/* Jiro Workbench — self-contained UI logic.
 *
 * No frameworks, no inline scripts, no remote assets: everything is built
 * with createElement/textContent so the page runs under the server's
 * `Content-Security-Policy: default-src 'self'` on an air-gapped LAN.
 */
(function () {
  "use strict";

  // ─────────────────────────────── helpers ──────────────────────────────

  function $(id) {
    return document.getElementById(id);
  }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function append(node, children) {
    for (var i = 0; i < children.length; i++) {
      var child = children[i];
      if (child === null || child === undefined || child === false) continue;
      if (Array.isArray(child)) append(node, child);
      else if (child instanceof Node) node.appendChild(child);
      else node.appendChild(document.createTextNode(String(child)));
    }
  }

  function el(tag, attrs) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        var value = attrs[key];
        if (value === null || value === undefined || value === false) return;
        if (key === "class") node.className = value;
        else if (key === "text") node.textContent = String(value);
        else if (key === "on") {
          Object.keys(value).forEach(function (evt) {
            node.addEventListener(evt, value[evt]);
          });
        } else if (value === true) node.setAttribute(key, "");
        else node.setAttribute(key, String(value));
      });
    }
    append(node, Array.prototype.slice.call(arguments, 2));
    return node;
  }

  function pad2(n) {
    n = Number(n) || 0;
    return n < 10 ? "0" + n : String(n);
  }

  function prettify(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/_/g, " ")
      .replace(/\b\w/g, function (ch) { return ch.toUpperCase(); });
  }

  function shortHash(value, length) {
    var s = String(value || "");
    if (!s) return "—";
    var n = length || 12;
    return s.length > n ? s.slice(0, n) + "…" : s;
  }

  function safeHref(url) {
    if (typeof url !== "string") return null;
    var u = url.trim();
    return /^https?:\/\//i.test(u) ? u : null;
  }

  function hostOf(url) {
    try { return new URL(url).hostname; } catch (e) { return ""; }
  }

  function displayUrl(url) {
    try {
      var u = new URL(url);
      var rest = (u.pathname && u.pathname !== "/" ? u.pathname : "") + (u.search || "");
      if (rest.length > 72) rest = rest.slice(0, 69) + "…";
      return u.hostname + rest;
    } catch (e) { return String(url || ""); }
  }

  function fmtRelative(ts) {
    if (!ts) return "";
    var diff = Date.now() / 1000 - Number(ts);
    if (diff < 10) return "just now";
    if (diff < 60) return Math.floor(diff) + "s ago";
    if (diff < 3600) return Math.floor(diff / 60) + "m ago";
    if (diff < 86400) return Math.floor(diff / 3600) + "h ago";
    if (diff < 86400 * 7) return Math.floor(diff / 86400) + "d ago";
    try { return new Date(ts * 1000).toLocaleDateString(); } catch (e) { return ""; }
  }

  function fmtDateTime(ts) {
    if (!ts) return "—";
    try { return new Date(ts * 1000).toLocaleString(); } catch (e) { return String(ts); }
  }

  function fmtClock(ts) {
    if (!ts) return "—";
    try { return new Date(ts * 1000).toLocaleTimeString(); } catch (e) { return "—"; }
  }

  function fmtLatency(ms) {
    var value = Number(ms) || 0;
    if (value >= 1000) return (value / 1000).toFixed(2) + " s";
    return Math.round(value) + " ms";
  }

  function fmtUptime(seconds) {
    var s = Math.max(0, Math.floor(Number(seconds) || 0));
    var d = Math.floor(s / 86400); s %= 86400;
    var h = Math.floor(s / 3600); s %= 3600;
    var m = Math.floor(s / 60); s %= 60;
    if (d) return d + "d " + h + "h " + m + "m";
    if (h) return h + "h " + m + "m";
    if (m) return m + "m " + s + "s";
    return s + "s";
  }

  function fmtBytes(n) {
    var v = Number(n) || 0;
    if (v < 1024) return v + " B";
    if (v < 1024 * 1024) return (v / 1024).toFixed(1) + " KB";
    return (v / (1024 * 1024)).toFixed(2) + " MB";
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { return true; }).catch(function () { return legacyCopy(text); });
    }
    return Promise.resolve(legacyCopy(text));
  }

  function legacyCopy(text) {
    try {
      var area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.className = "clipboard-fallback";
      document.body.appendChild(area);
      area.select();
      var ok = document.execCommand("copy");
      area.remove();
      return !!ok;
    } catch (e) { return false; }
  }

  function toast(message, kind) {
    var node = $("toast");
    if (!node) return;
    node.textContent = message;
    node.setAttribute("data-kind", kind || "");
    node.classList.add("is-visible");
    if (toast._timer) clearTimeout(toast._timer);
    toast._timer = setTimeout(function () { node.classList.remove("is-visible"); }, 4200);
  }

  function flash(message, kind) {
    var node = $("flash");
    if (!node) return;
    if (!message) { node.textContent = ""; node.classList.remove("is-visible"); node.removeAttribute("data-kind"); return; }
    node.textContent = message;
    node.setAttribute("data-kind", kind || "");
    node.classList.add("is-visible");
    if (flash._timer) clearTimeout(flash._timer);
    flash._timer = setTimeout(function () { node.classList.remove("is-visible"); }, 8000);
  }

  // ─────────────────────────────── API client ───────────────────────────

  var KEY_STORAGE = "jiro.workbench.key";
  var THEME_STORAGE = "jiro.workbench.theme";

  function apiKey() {
    try { return sessionStorage.getItem(KEY_STORAGE) || ""; } catch (e) { return ""; }
  }

  function setApiKey(value) {
    try {
      if (value) sessionStorage.setItem(KEY_STORAGE, value);
      else sessionStorage.removeItem(KEY_STORAGE);
    } catch (e) { /* storage unavailable: key lives for this page only */ }
  }

  function authHeaders(extra) {
    var headers = {};
    if (extra) Object.keys(extra).forEach(function (k) { headers[k] = extra[k]; });
    var key = apiKey();
    if (key) headers["Authorization"] = "Bearer " + key;
    return headers;
  }

  async function api(path, opts) {
    opts = opts || {};
    var headers = authHeaders({ Accept: "application/json" });
    var body = opts.body;
    if (body !== undefined && body !== null && typeof body !== "string") {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    var response;
    try {
      response = await fetch(path, {
        method: opts.method || "GET",
        headers: headers,
        body: body,
        cache: "no-store",
      });
    } catch (err) {
      var netErr = new Error("Cannot reach the Jiro server at this address.");
      netErr.status = 0;
      throw netErr;
    }
    var text = await response.text();
    var data = null;
    if (text) {
      try { data = JSON.parse(text); } catch (e) { data = text; }
    }
    if (!response.ok) {
      var detail = "";
      if (data && typeof data === "object") {
        detail = data.error || data.detail || data.message || "";
        if (typeof detail !== "string") detail = JSON.stringify(detail);
        if (data.error_code) detail += " [" + data.error_code + "]";
      }
      if (!detail) detail = "Request failed with HTTP " + response.status;
      var error = new Error(detail);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  async function downloadWithAuth(path, fallbackName) {
    try {
      var response = await fetch(path, { headers: authHeaders(), cache: "no-store" });
      if (!response.ok) {
        var msg = "Download failed (HTTP " + response.status + ")";
        try { var data = await response.json(); if (data && data.error) msg = data.error; } catch (e) { /* ignore */ }
        throw new Error(msg);
      }
      var blob = await response.blob();
      var name = fallbackName || "download.bin";
      var disposition = response.headers.get("Content-Disposition") || "";
      var match = /filename="?([^";]+)"?/i.exec(disposition);
      if (match) name = match[1];
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = name;
      a.rel = "noopener";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 5000);
      toast("Downloaded " + name, "success");
    } catch (err) {
      toast("Download failed: " + err.message, "error");
    }
  }

  // ─────────────────────────────── state ────────────────────────────────

  var STATUS_LABELS = {
    verified: "Verified",
    partial: "Partial",
    contradicted: "Contradicted",
    unsupported: "Unsupported",
    insufficient_evidence: "Refused",
  };
  var SCOPE_LABELS = { web: "Web", collection: "Private", both: "Web + Private" };
  var VIEW_META = {
    ask: { title: "Ask", subtitle: "Search the web and your own files. Every answer has receipts." },
    search: { title: "Search", subtitle: "Fast web search and private BM25 search, side by side." },
    collections: { title: "Collections", subtitle: "Private, local sources registered by the operator and queried with SQLite FTS5." },
    provenance: { title: "Provenance", subtitle: "Append-only ledger, hash-chain verification, and exportable audit packs." },
    engines: { title: "Engines", subtitle: "Observed engine health, rolling outcomes, circuit breakers and the canary." },
  };

  var state = {
    view: "ask",
    askScope: "web",
    searchScope: "web",
    collections: [],
    activeCollectionId: null,
    activeCollection: null,
    documents: [],
    ingestMode: "text",
    receipts: [],
    activePacketId: null,
    ledger: [],
    ledgerTotal: 0,
    ledgerExpanded: {},
    reportedOpen: {},
  };

  function statusLabel(status) {
    return STATUS_LABELS[status] || (status ? prettify(status) : "Unknown");
  }

  function engineLine(obj) {
    var requested = obj && obj.engine_requested ? String(obj.engine_requested) : "";
    var served = obj && obj.engine_served ? String(obj.engine_served) : "";
    if (requested && served && requested !== served) return requested + " → " + served;
    return served || requested || "—";
  }

  // ────────────────────────── shared renderers ──────────────────────────

  function renderLoading(title) {
    var card = el("div", { class: "loading-card", role: "status" });
    card.appendChild(el("div", { class: "loading-title", text: title || "Working…" }));
    ["w90", "w75", "w60", "w40"].forEach(function (cls) {
      card.appendChild(el("div", { class: "shimmer " + cls }));
    });
    return card;
  }

  function renderError(err, title) {
    var card = el("div", { class: "error-card", role: "alert" });
    card.appendChild(el("div", { class: "error-icon", "aria-hidden": "true", text: "!" }));
    var body = el("div");
    body.appendChild(el("div", { class: "error-title", text: title || "Something went wrong" }));
    body.appendChild(el("p", { class: "error-message", text: (err && err.message) || String(err) }));
    if (err && err.status === 403) {
      body.appendChild(el("p", { class: "error-hint", text: "The API key in use may lack the scope for this action. Set a key with more scopes in the sidebar footer." }));
    } else if (err && err.status === 401) {
      body.appendChild(el("p", { class: "error-hint", text: "Authentication is enabled on this instance. Open “API key” in the sidebar footer and paste a key with ask / verify scopes." }));
    } else if (err && err.status === 429) {
      body.appendChild(el("p", { class: "error-hint", text: "Rate limit reached for this key. Wait a few seconds and try again." }));
    } else if (err && err.status === 0) {
      body.appendChild(el("p", { class: "error-hint", text: "Is the Jiro server still running? Check the terminal that started it." }));
    }
    card.appendChild(body);
    return card;
  }

  function metaItem(label, value, mono, title) {
    var item = el("div", { class: "meta-item" });
    item.appendChild(el("span", { class: "meta-label", text: label }));
    item.appendChild(el("span", { class: "meta-value" + (mono ? " meta-mono" : ""), text: value || "—", title: title || null }));
    return item;
  }

  // ─────────────────────────── receipt cards ────────────────────────────

  function renderSource(src, index) {
    var isPrivate = src.label === "private" || src.source_type === "collection";
    var card = el("div", { class: "source-card" });
    var top = el("div", { class: "source-top" });
    top.appendChild(el("span", { class: "source-index", text: "[" + (src.index || index + 1) + "]" }));
    top.appendChild(el("span", { class: "chip " + (isPrivate ? "chip-private" : "chip-web"), text: isPrivate ? "Private" : "Web" }));
    top.appendChild(el("span", { class: "chip " + (src.fetched ? "chip-ok" : ""), text: src.fetched ? "fetched page" : "snippet" }));
    if (src.engine_served) top.appendChild(el("span", { class: "chip", text: src.engine_served }));
    card.appendChild(top);

    var title = el("div", { class: "source-title" });
    var href = safeHref(src.url);
    if (href) title.appendChild(el("a", { href: href, target: "_blank", rel: "noopener noreferrer", text: src.title || src.url }));
    else title.textContent = src.title || src.url || (isPrivate ? "Private document" : "Untitled source");
    card.appendChild(title);

    var snippet = (src.snippet || src.content || "").toString();
    if (snippet.length > 260) snippet = snippet.slice(0, 257) + "…";
    if (snippet) card.appendChild(el("p", { class: "source-snippet", text: snippet }));

    var meta = el("div", { class: "source-meta" });
    var host = hostOf(src.url);
    if (host) meta.appendChild(el("span", { text: host }));
    if (src.snapshot_hash) meta.appendChild(el("span", { class: "hash", title: "Snapshot SHA-256: " + src.snapshot_hash, text: "sha " + shortHash(src.snapshot_hash, 12) }));
    if (isPrivate) meta.appendChild(el("span", { class: "chip chip-private", text: "private doc" }));
    if (src.fetched_at) meta.appendChild(el("span", { text: "fetched " + fmtRelative(src.fetched_at) }));
    if (meta.childNodes.length) card.appendChild(meta);
    return card;
  }

  function renderDisagreements(disagreements) {
    var list = el("ul", { class: "disagreement-list" });
    disagreements.forEach(function (item) {
      var li = el("li", { class: "disagreement" });
      li.appendChild(el("strong", { text: "Conflict · " + prettify(item.kind || "disagreement") }));
      var who = item.title || hostOf(item.url) || item.url || "another source";
      li.appendChild(document.createTextNode(" " + who + (item.detail ? " — " + item.detail : "")));
      if (item.quote) li.appendChild(el("span", { class: "dis-quote", text: "“" + item.quote + "”" }));
      list.appendChild(li);
    });
    return list;
  }

  function renderClaim(packet, claim, index) {
    var status = claim.status || "unsupported";
    var item = el("li", { class: "claim status-" + status });
    var head = el("div", { class: "claim-head" });
    head.appendChild(el("span", { class: "claim-index", text: pad2(index + 1) }));
    head.appendChild(el("p", { class: "claim-text", text: claim.text || "" }));
    head.appendChild(el("span", { class: "claim-chip status-" + status, text: status }));
    item.appendChild(head);

    var receipt = claim.receipt;
    var flags = Array.isArray(claim.flags) ? claim.flags.slice() : [];
    if (!receipt) {
      var note = "No supporting quote found in the retrieved sources.";
      if (flags.length) note += " (" + flags.map(prettify).join(", ") + ")";
      item.appendChild(el("p", { class: "no-receipt", text: note }));
      return item;
    }

    var isPrivate = receipt.source_label === "private" || receipt.source_type === "collection";
    item.appendChild(el("blockquote", { class: "quote", text: "“" + (receipt.quote || "") + "”" }));

    var meta = el("div", { class: "receipt-meta" });
    meta.appendChild(el("span", { class: "chip " + (isPrivate ? "chip-private" : "chip-web"), text: isPrivate ? "Private" : "Web" }));
    var srcWrap = el("span", { class: "receipt-source" });
    var href = safeHref(receipt.url);
    if (href) srcWrap.appendChild(el("a", { class: "src-link", href: href, target: "_blank", rel: "noopener noreferrer", text: receipt.title || receipt.url }));
    else srcWrap.appendChild(el("span", { class: "receipt-title", text: receipt.title || receipt.url || "untitled source" }));
    var host = hostOf(receipt.url);
    if (host) srcWrap.appendChild(el("span", { class: "receipt-host", text: "· " + host }));
    else if (receipt.url && !href) srcWrap.appendChild(el("span", { class: "receipt-host", text: "· " + receipt.url }));
    meta.appendChild(srcWrap);

    if (receipt.snapshot_hash) {
      meta.appendChild(el("span", {
        class: "hash",
        title: "SHA-256 of the saved snapshot: " + receipt.snapshot_hash,
        text: "snap " + shortHash(receipt.snapshot_hash, 12),
      }));
    }
    meta.appendChild(el("span", { class: "chip", text: receipt.fetched ? "fetched page" : "snippet only" }));
    if (receipt.engine_served || receipt.engine_requested) {
      meta.appendChild(el("span", { class: "chip", text: "engine " + engineLine(receipt) }));
    }
    if (receipt.fetched_at) meta.appendChild(el("span", { class: "chip", text: "fetched " + fmtRelative(receipt.fetched_at) }));
    meta.appendChild(el("span", { class: "chip", text: "span " + (receipt.quote_start != null ? receipt.quote_start : 0) + "–" + (receipt.quote_end != null ? receipt.quote_end : 0) }));
    if (receipt.collection_id) meta.appendChild(el("span", { class: "chip chip-private", text: "collection doc" }));
    item.appendChild(meta);

    var independent = flags.filter(function (f) { return !String(f).startsWith("conflict:"); });
    if (independent.length) {
      var flagRow = el("div", { class: "flag-list" });
      independent.forEach(function (f) { flagRow.appendChild(el("span", { class: "flag", text: prettify(f) })); });
      item.appendChild(flagRow);
    }

    var disagreements = Array.isArray(receipt.disagreements) ? receipt.disagreements : [];
    if (disagreements.length) item.appendChild(renderDisagreements(disagreements));

    var slot = el("div", { class: "claim-verify" });
    var actions = el("div", { class: "claim-actions" });
    var verifyBtn = el("button", { class: "mini-btn", type: "button", text: "Verify claim", title: "Re-check the quote span against the saved snapshot" });
    verifyBtn.addEventListener("click", function () { verifyClaim(packet, claim, verifyBtn, slot); });
    actions.appendChild(verifyBtn);
    item.appendChild(actions);
    item.appendChild(slot);
    return item;
  }

  function verifyPacket(packet, button, slot) {
    var oldLabel = button.textContent;
    button.disabled = true;
    button.textContent = "Verifying…";
    clear(slot);
    api("/receipts/" + encodeURIComponent(packet.id) + "/verify", { method: "POST", body: {} })
      .then(function (res) {
        var counts = res.counts || {};
        var refused = res.status === "insufficient_evidence";
        var ok = !!res.packet_hash_valid && (counts.unsupported || 0) === 0 && res.status !== "unsupported";
        var text;
        if (refused && !counts.claims) {
          text = "Refusal re-verified · packet hash " + (res.packet_hash_valid ? "matches" : "does NOT match") +
            " · no unsupported claim was asserted" + (res.ledger_seq != null ? " · ledger #" + res.ledger_seq : "");
        } else {
          text = (ok ? "Re-verified against saved snapshots · " : "Verification found problems · ") +
            (counts.verified || 0) + " verified, " + (counts.partial || 0) + " partial, " + (counts.unsupported || 0) + " unsupported" +
            " · packet hash " + (res.packet_hash_valid ? "matches" : "does NOT match") +
            " · overall " + statusLabel(res.status) +
            (res.ledger_seq != null ? " · ledger #" + res.ledger_seq : "");
        }
        var banner = el("div", { class: "verify-banner " + (ok ? "verify-ok" : "verify-bad") });
        banner.appendChild(el("span", { class: "verify-mark", text: ok ? "✓" : "!" }));
        banner.appendChild(el("div", { text: text }));
        clear(slot);
        slot.appendChild(banner);
        toast(ok ? "Packet re-verified" : "Verification flagged problems", ok ? "success" : "error");
        refreshSummary();
        if (state.view === "provenance") loadProvenance();
      })
      .catch(function (err) {
        clear(slot);
        slot.appendChild(el("div", { class: "verify-banner verify-bad" },
          el("span", { class: "verify-mark", text: "!" }),
          el("div", { text: "Verify failed: " + err.message })));
      })
      .then(function () {
        button.disabled = false;
        button.textContent = oldLabel;
      });
  }

  function verifyClaim(packet, claim, button, slot) {
    var oldLabel = button.textContent;
    button.disabled = true;
    button.textContent = "Checking…";
    clear(slot);
    api("/verify", { method: "POST", body: { packet_id: packet.id, claim_id: claim.id } })
      .then(function (res) {
        var ok = !!res.quote_valid && res.status !== "unsupported";
        var flags = (res.flags || []).map(prettify).join(", ");
        var text = ok
          ? "Re-verified · " + statusLabel(res.status) + " · quote span matches the saved snapshot" + (flags ? " · " + flags : "")
          : "Not confirmed · " + statusLabel(res.status) + " · " + (flags || "quote span no longer matches its saved snapshot");
        if (res.ledger_seq != null) text += " · ledger #" + res.ledger_seq;
        clear(slot);
        slot.appendChild(el("div", { class: "inline-result " + (ok ? "ok" : "bad"), text: text }));
        refreshSummary();
        if (state.view === "provenance") loadProvenance();
      })
      .catch(function (err) {
        clear(slot);
        slot.appendChild(el("div", { class: "inline-result bad", text: "Verify failed: " + err.message }));
      })
      .then(function () {
        button.disabled = false;
        button.textContent = oldLabel;
      });
  }

  function renderPacket(packet) {
    var status = packet.status || "unsupported";
    var counts = packet.counts || {};
    var card = el("article", { class: "receipt-card status-" + status, "aria-label": "Evidence packet" });

    var head = el("div", { class: "packet-head" });
    var left = el("div", { class: "packet-query" });
    var badges = el("div", { class: "badge-row" });
    badges.appendChild(el("span", { class: "badge badge-" + status }, el("span", { class: "badge-dot", "aria-hidden": "true" }), statusLabel(status)));
    var scope = packet.scope || "web";
    badges.appendChild(el("span", { class: "chip " + (scope === "web" ? "chip-web" : "chip-private"), text: SCOPE_LABELS[scope] || scope }));
    if (counts.claims) {
      badges.appendChild(el("span", { class: "chip " + (counts.verified === counts.claims ? "chip-ok" : ""), text: (counts.verified || 0) + "/" + counts.claims + " verified" }));
      if (counts.partial) badges.appendChild(el("span", { class: "chip chip-warn", text: counts.partial + " partial" }));
      if (counts.unsupported) badges.appendChild(el("span", { class: "chip chip-bad", text: counts.unsupported + " unsupported" }));
    }
    if (packet.has_disagreements) badges.appendChild(el("span", { class: "chip chip-warn", text: "source disagreement" }));
    if (packet.ledger_seq != null) badges.appendChild(el("span", { class: "chip", text: "ledger #" + packet.ledger_seq }));
    left.appendChild(badges);
    left.appendChild(el("h3", { class: "packet-question", text: packet.query || "(no query)" }));
    head.appendChild(left);

    var slot = el("div", { class: "verify-slot" });
    var actions = el("div", { class: "packet-actions" });
    var verifyBtn = el("button", { class: "ghost-btn", type: "button", text: "Verify packet" });
    verifyBtn.addEventListener("click", function () { verifyPacket(packet, verifyBtn, slot); });
    actions.appendChild(verifyBtn);

    var copyBtn = el("button", { class: "ghost-btn", type: "button", text: "Copy JSON" });
    copyBtn.addEventListener("click", function () {
      copyText(JSON.stringify(packet, null, 2)).then(function (ok) {
        toast(ok ? "Packet JSON copied to clipboard" : "Copy failed — select the raw JSON below", ok ? "success" : "error");
      });
    });
    actions.appendChild(copyBtn);

    var bundleBtn = el("button", { class: "ghost-btn", type: "button", text: "Download bundle" });
    bundleBtn.addEventListener("click", function () {
      downloadWithAuth("/receipts/" + encodeURIComponent(packet.id) + "/bundle", "jiro-evidence-" + packet.id + ".zip");
    });
    actions.appendChild(bundleBtn);
    head.appendChild(actions);
    card.appendChild(head);
    card.appendChild(slot);

    if (packet.refusal) {
      var refusal = packet.refusal;
      var banner = el("div", { class: "refusal-banner" });
      banner.appendChild(el("div", { class: "refusal-icon", "aria-hidden": "true", text: "!" }));
      var body = el("div", { class: "refusal-body" });
      body.appendChild(el("strong", { text: "Refused — insufficient evidence" }));
      body.appendChild(el("p", { text: refusal.message || packet.answer || "No checkable claim could be tied to a retrieved source." }));
      body.appendChild(el("p", { class: "refusal-tip", text: "Reason: " + prettify(refusal.reason || "no_sources") + ". Try a narrower question, switch the scope to Both, or add a document to a collection." }));
      banner.appendChild(body);
      card.appendChild(banner);
    }

    var modelLabel = (packet.provider || "extractive") + (packet.model ? " / " + packet.model : "");
    card.appendChild(el("div", { class: "section-label" }, "Answer", el("span", { class: "count-chip", text: modelLabel })));
    card.appendChild(el("p", { class: "answer-text", text: packet.answer || "" }));

    var claims = Array.isArray(packet.claims) ? packet.claims : [];
    var claimsLabel = el("div", { class: "section-label" }, "Claims", el("span", { class: "count-chip", text: String(claims.length) }));
    if (claims.length) {
      claimsLabel.appendChild(el("span", {
        class: "count-chip",
        text: (counts.verified || 0) + " verified · " + (counts.partial || 0) + " partial · " + (counts.unsupported || 0) + " unsupported",
      }));
    }
    card.appendChild(claimsLabel);
    if (claims.length) {
      var claimList = el("ol", { class: "claim-list" });
      claims.forEach(function (claim, index) { claimList.appendChild(renderClaim(packet, claim, index)); });
      card.appendChild(claimList);
    } else {
      card.appendChild(el("div", { class: "empty-note", text: "No checkable claims were extracted from the answer." }));
    }

    var sources = Array.isArray(packet.sources) ? packet.sources : [];
    if (sources.length) {
      var block = el("div", { class: "sources-block" });
      block.appendChild(el("div", { class: "section-label" }, "Sources", el("span", { class: "count-chip", text: String(sources.length) })));
      var grid = el("div", { class: "sources-grid" });
      sources.forEach(function (src, i) { grid.appendChild(renderSource(src, i)); });
      block.appendChild(grid);
      card.appendChild(block);
    }

    var footer = el("div", { class: "packet-footer" });
    var meta = el("div", { class: "meta-grid" });
    meta.appendChild(metaItem("Packet ID", packet.id || "—", true));
    meta.appendChild(metaItem("Packet hash", shortHash(packet.packet_hash, 24), true, packet.packet_hash || ""));
    meta.appendChild(metaItem("Schema", packet.schema || "jiro.receipts/v1", true));
    meta.appendChild(metaItem("Engine", engineLine(packet), false));
    meta.appendChild(metaItem("Model", modelLabel, false));
    meta.appendChild(metaItem("Latency", fmtLatency(packet.latency_ms), false));
    meta.appendChild(metaItem("Created", fmtDateTime(packet.created_at), false));
    meta.appendChild(metaItem("Ledger", packet.ledger_seq != null ? "seq #" + packet.ledger_seq + " · hash-chained" : "—", false));
    footer.appendChild(meta);

    var details = el("details", { class: "raw-details" });
    details.appendChild(el("summary", { text: "Raw evidence packet (jiro.receipts/v1)" }));
    details.appendChild(el("pre", { class: "raw-pre", text: JSON.stringify(packet, null, 2) }));
    footer.appendChild(details);
    footer.appendChild(el("p", {
      class: "micro-copy disclaimer",
      text: packet.disclaimer || "Receipts support record-keeping and review, not legal certification, and do not guarantee source accuracy.",
    }));
    card.appendChild(footer);
    return card;
  }

  // ─────────────────────────────── Ask view ─────────────────────────────

  function setSegmented(container, attr, value) {
    if (!container) return;
    container.querySelectorAll(".seg").forEach(function (btn) {
      var active = btn.getAttribute("data-" + attr) === value;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function initAsk() {
    var form = $("ask-form");
    var scopeGroup = form.querySelector(".segmented");
    scopeGroup.addEventListener("click", function (ev) {
      var btn = ev.target.closest(".seg");
      if (!btn) return;
      state.askScope = btn.getAttribute("data-scope") || "web";
      setSegmented(scopeGroup, "scope", state.askScope);
    });
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      submitAsk();
    });
    $("ask-input").addEventListener("keydown", function (ev) {
      if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
        ev.preventDefault();
        submitAsk();
      }
    });
  }

  function submitAsk() {
    var input = $("ask-input");
    var query = input.value.trim();
    if (!query) { input.focus(); return; }
    var out = $("ask-output");
    $("ask-empty").classList.add("is-hidden");
    clear(out);
    var scope = state.askScope;
    out.appendChild(renderLoading(scope === "collection"
      ? "Searching private collections and checking every claim against quotes…"
      : "Searching, fetching pages, and checking every claim against exact quotes…"));
    var submit = $("ask-submit");
    submit.disabled = true;
    flash("");
    api("/ask", {
      method: "POST",
      body: {
        query: query,
        scope: scope,
        max_sources: Number($("ask-sources").value) || 5,
      },
    }).then(function (packet) {
      clear(out);
      state.activePacketId = packet.id;
      out.appendChild(renderPacket(packet));
      flash("");
      if (packet.status === "insufficient_evidence") {
        flash("Jiro refused to answer: there was not enough evidence to tie a claim to a source.", "error");
      } else if (packet.status === "contradicted") {
        flash("Sources disagree on this answer. Check the conflict flags before relying on it.", "error");
      }
      refreshHistory();
      refreshSummary();
      refreshHealth();
    }).catch(function (err) {
      clear(out);
      out.appendChild(renderError(err, "Ask failed"));
    }).then(function () {
      submit.disabled = false;
    });
  }

  // ─────────────────────────────── History ──────────────────────────────

  function refreshHistory() {
    return api("/receipts?limit=30").then(function (data) {
      state.receipts = (data && data.packets) || [];
      renderHistory();
    }).catch(function (err) {
      var box = $("history-list");
      clear(box);
      box.appendChild(el("div", { class: "side-empty", text: err.status === 401 ? "Add an API key to load receipts." : "Could not load receipts: " + err.message }));
    });
  }

  function renderHistory() {
    var box = $("history-list");
    clear(box);
    if (!state.receipts.length) {
      box.appendChild(el("div", { class: "side-empty", text: "No receipts yet. Ask a question to create one." }));
      return;
    }
    state.receipts.forEach(function (packet) {
      var active = packet.id === state.activePacketId;
      var btn = el("button", {
        class: "history-item" + (active ? " is-active" : ""),
        type: "button",
        title: packet.query || "receipt",
        "aria-current": active ? "true" : null,
      });
      btn.appendChild(el("span", { class: "history-query", text: packet.query || "(no query)" }));
      var meta = el("span", { class: "history-meta" });
      meta.appendChild(el("span", { class: "history-status hs-" + packet.status },
        el("span", { class: "dot", "aria-hidden": "true" }), statusLabel(packet.status)));
      meta.appendChild(el("span", { text: "· " + fmtRelative(packet.created_at) }));
      btn.appendChild(meta);
      btn.addEventListener("click", function () { openPacket(packet.id); });
      box.appendChild(btn);
    });
  }

  function openPacket(packetId) {
    if (!packetId) return;
    showView("ask", true);
    var out = $("ask-output");
    $("ask-empty").classList.add("is-hidden");
    clear(out);
    out.appendChild(renderLoading("Opening receipt…"));
    api("/receipts/" + encodeURIComponent(packetId)).then(function (packet) {
      state.activePacketId = packet.id;
      clear(out);
      out.appendChild(renderPacket(packet));
      var input = $("ask-input");
      if (!input.value.trim() && packet.query) input.value = packet.query;
      setSegmented($("ask-form").querySelector(".segmented"), "scope", packet.scope || "web");
      state.askScope = packet.scope || "web";
      renderHistory();
      flash("");
    }).catch(function (err) {
      clear(out);
      out.appendChild(renderError(err, "Could not open receipt"));
    });
  }

  // ─────────────────────────────── Search ───────────────────────────────

  function initSearch() {
    var form = $("search-form");
    var scopeGroup = $("search-scope-group");
    scopeGroup.addEventListener("click", function (ev) {
      var btn = ev.target.closest(".seg");
      if (!btn) return;
      state.searchScope = btn.getAttribute("data-scope") || "web";
      setSegmented(scopeGroup, "scope", state.searchScope);
    });
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      submitSearch();
    });
  }

  function renderWebSection(data) {
    var results = (data && data.organic_results) || [];
    var meta = (data && data.search_metadata) || {};
    var wrap = el("div", { class: "result-section" });
    var head = el("div", { class: "result-section-head" });
    head.appendChild(el("div", { class: "result-section-title" }, "Web results", el("span", { class: "count-chip", text: String(results.length) })));
    var chips = el("div", { class: "badge-row" });
    if (meta.engine) chips.appendChild(el("span", { class: "chip chip-web", text: "engine " + meta.engine }));
    if (meta.engine_requested && meta.engine_requested !== meta.engine) chips.appendChild(el("span", { class: "chip", text: "requested " + meta.engine_requested }));
    if (meta.cached) chips.appendChild(el("span", { class: "chip chip-ok", text: "cached" }));
    if (meta.total_time_ms != null) chips.appendChild(el("span", { class: "chip", text: Math.round(Number(meta.total_time_ms)) + " ms" }));
    if (meta.engines_failed && meta.engines_failed.length) chips.appendChild(el("span", { class: "chip chip-warn", text: "fallback: " + meta.engines_failed.join(", ") }));
    head.appendChild(chips);
    wrap.appendChild(head);

    if (!results.length) {
      wrap.appendChild(el("div", { class: "empty-note", text: meta.error || "No web results returned. Try another engine or a shorter query." }));
      return wrap;
    }
    var list = el("div", { class: "result-list" });
    results.forEach(function (r, i) {
      var card = el("article", { class: "result-card" });
      card.appendChild(el("div", { class: "result-index", text: String(i + 1) }));
      var body = el("div", { class: "result-body" });
      var title = el("h4", { class: "result-title" });
      var href = safeHref(r.link);
      if (href) title.appendChild(el("a", { href: href, target: "_blank", rel: "noopener noreferrer", text: r.title || r.link }));
      else title.textContent = r.title || r.link || "Untitled result";
      body.appendChild(title);
      if (r.link) body.appendChild(el("div", { class: "result-url", text: displayUrl(r.link) }));
      if (r.snippet) body.appendChild(el("p", { class: "result-snippet", text: r.snippet }));
      var srcRow = el("div", { class: "result-source" });
      if (r.source) srcRow.appendChild(el("span", { class: "chip", text: r.source }));
      if (r.displayed_link) srcRow.appendChild(el("span", { class: "chip", text: r.displayed_link }));
      if (r.date) srcRow.appendChild(el("span", { class: "chip", text: r.date }));
      if (r.position) srcRow.appendChild(el("span", { class: "chip", text: "#" + r.position }));
      if (srcRow.childNodes.length) body.appendChild(srcRow);
      card.appendChild(body);
      list.appendChild(card);
    });
    wrap.appendChild(list);
    return wrap;
  }

  function renderCollectionHits(data) {
    var hits = (data && data.results) || [];
    var wrap = el("div", { class: "result-section" });
    var head = el("div", { class: "result-section-head" });
    head.appendChild(el("div", { class: "result-section-title" }, "Private collections", el("span", { class: "count-chip", text: String(hits.length) })));
    var chips = el("div", { class: "badge-row" });
    chips.appendChild(el("span", { class: "chip chip-private", text: "SQLite FTS5 · BM25" }));
    chips.appendChild(el("span", { class: "chip", text: "collections " + (data ? data.collections_searched : 0) }));
    if (data && data.latency_ms != null) chips.appendChild(el("span", { class: "chip", text: fmtLatency(data.latency_ms) }));
    if (data && data.ledger_seq != null) chips.appendChild(el("span", { class: "chip", text: "ledger #" + data.ledger_seq }));
    head.appendChild(chips);
    wrap.appendChild(head);

    if (!hits.length) {
      wrap.appendChild(el("div", { class: "empty-note", text: "No private matches. Add documents in Collections, or ask with scope Both to combine web and private sources." }));
      return wrap;
    }
    var list = el("div", { class: "result-list" });
    hits.forEach(function (h, i) {
      var card = el("article", { class: "result-card" });
      card.appendChild(el("div", { class: "result-index", text: String(i + 1) }));
      var body = el("div", { class: "result-body" });
      body.appendChild(el("h4", { class: "result-title", text: h.title || h.uri || "Private document" }));
      if (h.uri) body.appendChild(el("div", { class: "result-url", text: h.uri }));
      var snippet = String(h.snippet || h.text || "");
      if (snippet.length > 520) snippet = snippet.slice(0, 517) + "…";
      if (snippet) body.appendChild(el("p", { class: "result-snippet", text: snippet }));
      var srcRow = el("div", { class: "result-source" });
      srcRow.appendChild(el("span", { class: "chip chip-private", text: "Private" }));
      if (h.collection_name) srcRow.appendChild(el("span", { class: "chip", text: h.collection_name }));
      if (h.source_type) srcRow.appendChild(el("span", { class: "chip", text: h.source_type }));
      if (h.chunk_index != null) srcRow.appendChild(el("span", { class: "chip", text: "chunk " + (Number(h.chunk_index) + 1) }));
      if (h.score != null) srcRow.appendChild(el("span", { class: "chip", text: "score " + Number(h.score).toFixed(3) }));
      if (h.content_sha256) srcRow.appendChild(el("span", { class: "hash", title: "Document SHA-256: " + h.content_sha256, text: "sha " + shortHash(h.content_sha256, 12) }));
      body.appendChild(srcRow);
      card.appendChild(body);
      list.appendChild(card);
    });
    wrap.appendChild(list);
    return wrap;
  }

  function submitSearch() {
    var input = $("search-input");
    var query = input.value.trim();
    if (!query) { input.focus(); return; }
    var scope = state.searchScope;
    var engine = $("search-engine").value || "auto";
    var num = Number($("search-num").value) || 10;
    var out = $("search-output");
    var meta = $("search-meta");
    $("search-empty").classList.add("is-hidden");
    clear(out);
    clear(meta);
    out.appendChild(renderLoading(scope === "collection" ? "Searching private collections with BM25…" : "Searching…"));
    var submit = $("search-submit");
    submit.disabled = true;

    var webPromise = function () {
      var url = "/search?q=" + encodeURIComponent(query) + "&engine=" + encodeURIComponent(engine) + "&num=" + encodeURIComponent(String(num));
      return api(url);
    };
    var colPromise = function () {
      return api("/collections/search", { method: "POST", body: { query: query, limit: Math.min(Math.max(num, 1), 50) } });
    };

    var work;
    if (scope === "web") {
      work = webPromise().then(function (data) {
        clear(out);
        out.appendChild(renderWebSection(data));
        meta.appendChild(el("span", { text: "Web search · engine " + ((data.search_metadata || {}).engine || engine) }));
      });
    } else if (scope === "collection") {
      work = colPromise().then(function (data) {
        clear(out);
        out.appendChild(renderCollectionHits(data));
        meta.appendChild(el("span", { text: "Private search · " + (data.count || 0) + " hit(s) across " + (data.collections_searched || 0) + " collection(s) · " + fmtLatency(data.latency_ms) }));
      });
    } else {
      work = Promise.allSettled([webPromise(), colPromise()]).then(function (settled) {
        clear(out);
        var web = settled[0], col = settled[1];
        if (web.status === "fulfilled") out.appendChild(renderWebSection(web.value));
        else out.appendChild(renderError(web.reason, "Web search failed"));
        if (col.status === "fulfilled") out.appendChild(renderCollectionHits(col.value));
        else out.appendChild(renderError(col.reason, "Private search failed"));
        meta.appendChild(el("span", { text: "Web + private search · both sides queried separately" }));
        if (col.status === "fulfilled") refreshSummary();
      });
    }

    work.catch(function (err) {
      clear(out);
      out.appendChild(renderError(err, "Search failed"));
    }).then(function () {
      submit.disabled = false;
    });
  }

  // ───────────────────────────── Collections ────────────────────────────

  function initCollections() {
    $("new-collection-toggle").addEventListener("click", function () {
      var form = $("collection-create-form");
      form.classList.toggle("is-hidden");
      if (!form.classList.contains("is-hidden")) $("collection-name").focus();
    });
    $("collection-create-cancel").addEventListener("click", function () {
      $("collection-create-form").classList.add("is-hidden");
      $("collection-create-form").reset();
    });
    $("collection-create-form").addEventListener("submit", function (ev) {
      ev.preventDefault();
      createCollection();
    });
    $("collection-delete").addEventListener("click", function () { deleteActiveCollection(); });
    $("ingest-mode").addEventListener("click", function (ev) {
      var btn = ev.target.closest(".seg");
      if (!btn) return;
      state.ingestMode = btn.getAttribute("data-mode") || "text";
      setSegmented($("ingest-mode"), "mode", state.ingestMode);
      updateIngestMode();
    });
    $("ingest-form").addEventListener("submit", function (ev) {
      ev.preventDefault();
      submitIngest();
    });
  }

  function updateIngestMode() {
    var mode = state.ingestMode;
    $("ingest-text-wrap").classList.toggle("is-hidden", mode !== "text");
    $("ingest-path-wrap").classList.toggle("is-hidden", mode !== "path");
    $("ingest-url-wrap").classList.toggle("is-hidden", mode !== "url");
    $("ingest-title-wrap").classList.toggle("is-hidden", mode === "path");
  }

  function renderRoots(roots) {
    var box = $("roots-list");
    clear(box);
    if (!roots || !roots.length) {
      box.appendChild(el("div", { class: "micro-copy", text: "No roots registered. Set collections.roots in config or JIRO_COLLECTION_ROOTS to allow file ingestion." }));
      return;
    }
    roots.forEach(function (root) {
      var row = el("div", { class: "root-row" });
      row.appendChild(el("span", { class: "root-alias", text: "root://" + root.alias + "/" }));
      row.appendChild(el("span", { class: "root-path", text: root.path }));
      box.appendChild(row);
    });
  }

  function loadCollections(selectId) {
    return Promise.all([api("/collections"), api("/collections/roots")]).then(function (results) {
      var list = results[0] || {};
      var roots = results[1] || {};
      state.collections = list.collections || [];
      renderRoots(roots.roots || []);
      renderCollectionsList();
      var wanted = selectId || state.activeCollectionId;
      var exists = wanted && state.collections.some(function (c) { return c.id === wanted; });
      if (exists) return selectCollection(wanted, true);
      state.activeCollectionId = null;
      state.activeCollection = null;
      state.documents = [];
      $("collection-panel").classList.add("is-hidden");
      $("collection-empty").classList.remove("is-hidden");
    }).catch(function (err) {
      var box = $("collections-list");
      clear(box);
      box.appendChild(el("div", { class: "inline-error", text: err.status === 401 ? "Add an API key in the sidebar to load collections." : "Could not load collections: " + err.message }));
    });
  }

  function renderCollectionsList() {
    var box = $("collections-list");
    clear(box);
    if (!state.collections.length) {
      box.appendChild(el("div", { class: "empty-note", text: "No collections yet. Create one, then add notes, files from registered roots, or URLs." }));
      return;
    }
    state.collections.forEach(function (coll) {
      var active = coll.id === state.activeCollectionId;
      var btn = el("button", {
        class: "collection-item" + (active ? " is-active" : ""),
        type: "button",
        "aria-current": active ? "true" : null,
      });
      btn.appendChild(el("span", { class: "collection-name", text: coll.name }));
      var meta = (coll.document_count || 0) + " doc" + ((coll.document_count || 0) === 1 ? "" : "s") + " · " + (coll.chunk_count || 0) + " chunks";
      btn.appendChild(el("span", { class: "collection-meta", text: meta }));
      btn.addEventListener("click", function () { selectCollection(coll.id); });
      box.appendChild(btn);
    });
  }

  function createCollection() {
    var name = $("collection-name").value.trim();
    if (!name) { $("collection-name").focus(); return; }
    var description = $("collection-desc").value.trim();
    api("/collections", { method: "POST", body: { name: name, description: description } }).then(function (coll) {
      $("collection-create-form").reset();
      $("collection-create-form").classList.add("is-hidden");
      toast("Collection created", "success");
      refreshSummary();
      return loadCollections(coll.id);
    }).catch(function (err) {
      toast("Create failed: " + err.message, "error");
    });
  }

  function selectCollection(collectionId, quiet) {
    state.activeCollectionId = collectionId;
    renderCollectionsList();
    return Promise.all([
      api("/collections/" + encodeURIComponent(collectionId)),
      api("/collections/" + encodeURIComponent(collectionId) + "/documents"),
    ]).then(function (results) {
      if (state.activeCollectionId !== collectionId) return;
      state.activeCollection = results[0];
      state.documents = (results[1] && results[1].documents) || [];
      renderCollectionDetail();
    }).catch(function (err) {
      if (!quiet) toast("Could not open collection: " + err.message, "error");
    });
  }

  function renderCollectionDetail() {
    var coll = state.activeCollection;
    if (!coll) return;
    $("collection-empty").classList.add("is-hidden");
    $("collection-panel").classList.remove("is-hidden");
    $("collection-title").textContent = coll.name || "Collection";
    $("collection-description").textContent = coll.description || "Private to this instance. Search uses SQLite FTS5 with BM25 ranking.";
    $("collection-stats").textContent = (coll.document_count || 0) + " docs · " + (coll.chunk_count || 0) + " chunks";
    renderDocuments();
  }

  function renderDocuments() {
    var box = $("documents-list");
    clear(box);
    if (!state.documents.length) {
      box.appendChild(el("div", { class: "empty-note", text: "No documents yet. Paste text above, ingest a file from a registered root (root://alias/path), or fetch a URL." }));
      return;
    }
    state.documents.forEach(function (doc) {
      var item = el("div", { class: "doc-item" });
      var head = el("div", { class: "doc-head" });
      var info = el("div");
      info.appendChild(el("div", { class: "doc-title", text: doc.title || doc.uri || "Untitled document" }));
      var metaParts = [doc.source_type || "document", doc.uri || "", (doc.chunk_count || 0) + " chunks", fmtBytes(doc.size_bytes), "sha " + shortHash(doc.content_sha256, 12)];
      info.appendChild(el("div", { class: "doc-meta", text: metaParts.filter(Boolean).join(" · ") }));
      head.appendChild(info);

      var actions = el("div", { class: "doc-actions" });
      var slot = el("div", { class: "doc-slot" });
      var viewBtn = el("button", { class: "mini-btn", type: "button", text: "View" });
      viewBtn.addEventListener("click", function () { toggleDocument(doc, viewBtn, slot); });
      actions.appendChild(viewBtn);
      var delBtn = el("button", { class: "danger-btn", type: "button", text: "Delete" });
      delBtn.addEventListener("click", function () { deleteDocument(doc, delBtn); });
      actions.appendChild(delBtn);
      head.appendChild(actions);
      item.appendChild(head);
      item.appendChild(slot);
      box.appendChild(item);
    });
  }

  function toggleDocument(doc, button, slot) {
    if (slot.firstChild) {
      clear(slot);
      button.textContent = "View";
      return;
    }
    button.disabled = true;
    api("/collections/" + encodeURIComponent(doc.collection_id) + "/documents/" + encodeURIComponent(doc.id)).then(function (full) {
      clear(slot);
      var text = full.content || "(document has no stored text)";
      if (text.length > 20000) text = text.slice(0, 20000) + "\n… (truncated in preview)";
      slot.appendChild(el("pre", { class: "doc-content", text: text }));
      button.textContent = "Hide";
    }).catch(function (err) {
      clear(slot);
      slot.appendChild(el("div", { class: "inline-error", text: "Could not load document: " + err.message }));
    }).then(function () {
      button.disabled = false;
    });
  }

  function deleteDocument(doc, button) {
    var label = doc.title || doc.uri || "this document";
    if (!window.confirm("Remove “" + label + "” from this collection?")) return;
    button.disabled = true;
    api("/collections/" + encodeURIComponent(doc.collection_id) + "/documents/" + encodeURIComponent(doc.id), { method: "DELETE" })
      .then(function () {
        toast("Document removed", "success");
        refreshSummary();
        return selectCollection(doc.collection_id, true);
      })
      .catch(function (err) {
        button.disabled = false;
        toast("Delete failed: " + err.message, "error");
      });
  }

  function deleteActiveCollection() {
    var coll = state.activeCollection;
    if (!coll) return;
    if (!window.confirm("Delete collection “" + coll.name + "” and its entire local index? This cannot be undone.")) return;
    api("/collections/" + encodeURIComponent(coll.id), { method: "DELETE" }).then(function () {
      toast("Collection deleted", "success");
      state.activeCollectionId = null;
      state.activeCollection = null;
      refreshSummary();
      return loadCollections();
    }).catch(function (err) {
      toast("Delete failed: " + err.message, "error");
    });
  }

  function submitIngest() {
    var coll = state.activeCollection;
    if (!coll) return;
    var mode = state.ingestMode;
    var body = {};
    var feedback = $("ingest-feedback");
    feedback.className = "inline-feedback";
    feedback.textContent = "";
    if (mode === "text") {
      var text = $("ingest-text").value;
      if (!text.trim()) { feedback.classList.add("bad"); feedback.textContent = "Paste some text, Markdown, HTML, JSON or CSV first."; $("ingest-text").focus(); return; }
      body.text = text;
      body.title = $("ingest-title").value.trim();
    } else if (mode === "path") {
      var path = $("ingest-path").value.trim();
      if (!path) { feedback.classList.add("bad"); feedback.textContent = "Enter a file path inside a registered root or a root://alias/relative URI."; $("ingest-path").focus(); return; }
      body.path = path;
    } else {
      var url = $("ingest-url").value.trim();
      if (!url) { feedback.classList.add("bad"); feedback.textContent = "Enter an http(s) URL to fetch through the SSRF/robots-checked scraper."; $("ingest-url").focus(); return; }
      body.url = url;
      body.title = $("ingest-title").value.trim();
    }
    var submit = $("ingest-submit");
    submit.disabled = true;
    submit.textContent = "Adding…";
    api("/collections/" + encodeURIComponent(coll.id) + "/documents", { method: "POST", body: body }).then(function (res) {
      var doc = res.document || {};
      var verb = res.status === "created" ? "Added" : res.status === "updated" ? "Updated" : "Unchanged (same content hash)";
      feedback.classList.add("ok");
      feedback.textContent = verb + " · " + (res.chunks || doc.chunk_count || 0) + " chunk(s) indexed" + (res.latency_ms != null ? " · " + fmtLatency(res.latency_ms) : "");
      $("ingest-text").value = "";
      $("ingest-path").value = "";
      $("ingest-url").value = "";
      $("ingest-title").value = "";
      toast(verb + ": " + (doc.title || "document"), "success");
      refreshSummary();
      return selectCollection(coll.id, true);
    }).catch(function (err) {
      feedback.classList.add("bad");
      feedback.textContent = err.message;
    }).then(function () {
      submit.disabled = false;
      submit.textContent = "Add to collection";
    });
  }

  // ───────────────────────────── Provenance ─────────────────────────────

  function initProvenance() {
    $("prov-verify-btn").addEventListener("click", function () {
      var btn = $("prov-verify-btn");
      btn.disabled = true;
      api("/provenance/verify").then(function (res) {
        var banner = $("prov-verify-result");
        banner.className = "verify-banner " + (res.valid ? "verify-ok" : "verify-bad");
        clear(banner);
        var text = res.valid
          ? "Chain valid · " + (res.entries || 0) + " entries · head " + shortHash(res.head, 20)
          : "Chain broken at seq " + (res.first_broken_seq != null ? res.first_broken_seq : "?") + " · " + ((res.errors || [])[0] || "hash mismatch");
        banner.appendChild(el("span", { class: "verify-mark", text: res.valid ? "✓" : "!" }));
        banner.appendChild(el("div", { text: text }));
        toast(res.valid ? "Ledger chain valid" : "Ledger chain broken", res.valid ? "success" : "error");
        loadProvenance();
      }).catch(function (err) {
        var banner = $("prov-verify-result");
        banner.className = "verify-banner verify-bad";
        clear(banner);
        banner.appendChild(el("span", { class: "verify-mark", text: "!" }));
        banner.appendChild(el("div", { text: "Verify failed: " + err.message }));
      }).then(function () { btn.disabled = false; });
    });
  }

  function renderProvenanceSummary(summary) {
    $("stat-ledger").textContent = String(summary.ledger_entries != null ? summary.ledger_entries : "—");
    $("stat-packets").textContent = String(summary.packets != null ? summary.packets : "—");
    $("stat-collections").textContent = String(summary.collections != null ? summary.collections : "—");
    var chain = summary.chain || {};
    var chainCard = $("stat-chain-card");
    chainCard.classList.remove("good", "bad", "warn");
    chainCard.classList.add(chain.valid ? "good" : "bad");
    $("stat-chain").textContent = chain.valid ? "Valid" : "Broken";
    var sub = "checked on load";
    if (!chain.valid && chain.first_broken_seq != null) sub = "first broken at seq " + chain.first_broken_seq;
    else if (chain.head) sub = "head " + shortHash(chain.head, 16);
    if (!summary.ledger_entries) sub = "empty ledger";
    $("stat-chain-sub").textContent = sub;
    if (summary.disclaimer) $("prov-disclaimer").textContent = summary.disclaimer;
    var pill = $("ledger-pill");
    pill.textContent = "ledger " + (chain.valid ? "ok" : "broken") + " · " + (summary.ledger_entries != null ? summary.ledger_entries : 0);
    pill.className = "pill " + (chain.valid ? "pill-ok" : "pill-bad");
  }

  function refreshSummary() {
    return api("/provenance/summary").then(function (summary) {
      renderProvenanceSummary(summary);
      return summary;
    }).catch(function () {
      var pill = $("ledger-pill");
      pill.textContent = "ledger —";
      pill.className = "pill";
    });
  }

  function loadProvenance() {
    return Promise.all([api("/provenance/summary"), api("/provenance/ledger?limit=200")]).then(function (results) {
      renderProvenanceSummary(results[0]);
      var ledger = results[1];
      state.ledger = ledger.entries || [];
      state.ledgerTotal = ledger.total != null ? ledger.total : state.ledger.length;
      renderLedger();
    }).catch(function (err) {
      var body = $("ledger-body");
      clear(body);
      var row = el("tr");
      var cell = el("td", { colspan: "8" });
      cell.appendChild(el("div", { class: "inline-error", text: err.status === 401 ? "Add an API key in the sidebar to load the provenance ledger." : "Could not load provenance: " + err.message }));
      row.appendChild(cell);
      body.appendChild(row);
    });
  }

  function ledgerStatusClass(status) {
    var s = String(status || "");
    if (s === "verified" || s === "ok") return "good";
    if (s === "partial" || s === "insufficient_evidence" || s === "refused") return "warn";
    if (s === "unsupported" || s === "contradicted" || s === "error" || s === "failed") return "bad";
    return "";
  }

  function ledgerQueryLabel(entry) {
    if (entry.query) return entry.query;
    if (entry.packet_id) return "packet " + entry.packet_id;
    var cols = entry.collection_ids || [];
    if (cols.length) return "collections: " + cols.join(", ");
    return "—";
  }

  function renderLedger() {
    var body = $("ledger-body");
    var empty = $("ledger-empty");
    clear(body);
    if (!state.ledger.length) {
      empty.classList.remove("is-hidden");
      return;
    }
    empty.classList.add("is-hidden");
    state.ledger.forEach(function (entry) {
      var seq = entry.seq;
      var expanded = !!state.ledgerExpanded[seq];
      var details = entry.details || {};
      var row = el("tr", { class: "ledger-row", dataset: { seq: String(seq) } });
      row.appendChild(el("td", { class: "seq-cell", text: "#" + seq }));
      row.appendChild(el("td", { text: fmtClock(entry.created_at), title: fmtDateTime(entry.created_at) }));
      row.appendChild(el("td", {}, el("span", { class: "event-chip event-" + (entry.event_type || "event"), text: prettify(entry.event_type || "event") })));
      row.appendChild(el("td", { class: "ledger-query", text: ledgerQueryLabel(entry) }));
      row.appendChild(el("td", { text: engineLine(entry) }));
      var statusText = details.status || (entry.event_type === "collection_ingest" ? "stored" : "recorded");
      row.appendChild(el("td", {}, el("span", { class: "status-text " + ledgerStatusClass(statusText), text: prettify(statusText) })));
      row.appendChild(el("td", {}, el("span", { class: "hash", title: "Entry hash: " + (entry.entry_hash || ""), text: shortHash(entry.entry_hash, 10) })));
      var expandBtn = el("button", {
        class: "expand-btn",
        type: "button",
        "aria-expanded": expanded ? "true" : "false",
        "aria-label": "Toggle ledger entry " + seq,
        text: expanded ? "−" : "+",
      });
      row.appendChild(el("td", {}, expandBtn));
      function toggle() {
        if (state.ledgerExpanded[seq]) delete state.ledgerExpanded[seq];
        else state.ledgerExpanded[seq] = true;
        renderLedger();
      }
      expandBtn.addEventListener("click", function (ev) { ev.stopPropagation(); toggle(); });
      row.addEventListener("click", toggle);
      body.appendChild(row);

      if (expanded) {
        var detailRow = el("tr", { class: "ledger-detail-row" });
        var cell = el("td", { colspan: "8" });
        var box = el("div", { class: "ledger-detail" });
        var actions = el("div", { class: "ledger-detail-actions" });
        if (entry.packet_id) {
          var openBtn = el("button", { class: "mini-btn", type: "button", text: "Open packet" });
          openBtn.addEventListener("click", function () { openPacket(entry.packet_id); });
          actions.appendChild(openBtn);
          var bundleBtn = el("button", { class: "mini-btn", type: "button", text: "Evidence bundle" });
          bundleBtn.addEventListener("click", function () {
            downloadWithAuth("/receipts/" + encodeURIComponent(entry.packet_id) + "/bundle", "jiro-evidence-" + entry.packet_id + ".zip");
          });
          actions.appendChild(bundleBtn);
        }
        var copyBtn = el("button", { class: "mini-btn", type: "button", text: "Copy entry JSON" });
        copyBtn.addEventListener("click", function () {
          copyText(JSON.stringify(entry, null, 2)).then(function (ok) { toast(ok ? "Ledger entry copied" : "Copy failed", ok ? "success" : "error"); });
        });
        actions.appendChild(copyBtn);
        actions.appendChild(el("span", { class: "micro-copy", text: "prev " + shortHash(entry.prev_hash, 14) + " → hash " + shortHash(entry.entry_hash, 14) }));
        box.appendChild(actions);
        box.appendChild(el("pre", { class: "ledger-json", text: JSON.stringify(entry, null, 2) }));
        cell.appendChild(box);
        detailRow.appendChild(cell);
        body.appendChild(detailRow);
      }
    });
    if (state.ledgerTotal > state.ledger.length) {
      // Show a compact note row when the ledger is longer than the page.
      var noteRow = el("tr");
      var noteCell = el("td", { colspan: "8" });
      noteCell.appendChild(el("div", { class: "micro-copy", text: "Showing the most recent " + state.ledger.length + " of " + state.ledgerTotal + " entries. Export JSONL for the full ledger." }));
      noteRow.appendChild(noteCell);
      body.appendChild(noteRow);
    }
  }

  // ─────────────────────────────── Engines ──────────────────────────────

  function stateClass(engineState) {
    if (engineState === "open") return "state-bad";
    if (engineState === "closed") return "state-ok";
    return "state-unknown";
  }

  function metric(label, value) {
    var box = el("div", { class: "metric" });
    box.appendChild(el("span", { class: "metric-label", text: label }));
    box.appendChild(el("span", { class: "metric-value", text: value }));
    return box;
  }

  function renderEngineHealthCard(name, info) {
    info = info || {};
    var card = el("div", { class: "engine-card" });
    var top = el("div", { class: "engine-top" });
    top.appendChild(el("span", { class: "engine-name", text: name }));
    var st = info.state || "unknown";
    top.appendChild(el("span", { class: "engine-state " + stateClass(st), text: st }));
    card.appendChild(top);
    var metrics = el("div", { class: "engine-metrics" });
    var rate = info.success_rate != null ? Math.round(Number(info.success_rate) * 100) + "%" : "—";
    metrics.appendChild(metric("success", rate));
    metrics.appendChild(metric("samples", String(info.samples != null ? info.samples : 0)));
    metrics.appendChild(metric("ok / failed", (info.ok != null ? info.ok : 0) + " / " + (info.failed != null ? info.failed : 0)));
    metrics.appendChild(metric("consec. fails", String(info.consecutive_failures != null ? info.consecutive_failures : 0)));
    metrics.appendChild(metric("last ok", info.last_success_ago_s != null ? fmtUptime(info.last_success_ago_s) + " ago" : "—"));
    metrics.appendChild(metric("cooldown", info.cooldown_remaining_s != null && info.cooldown_remaining_s > 0 ? fmtUptime(info.cooldown_remaining_s) : "none"));
    card.appendChild(metrics);
    if (info.last_error) {
      card.appendChild(el("div", { class: "engine-error", text: String(info.last_error).slice(0, 160) }));
    }
    return card;
  }

  function renderCanary(canary) {
    var box = $("canary-box");
    clear(box);
    if (!canary) {
      box.appendChild(el("div", { class: "empty-note", text: "Canary status unavailable." }));
      return;
    }
    if (!canary.enabled) {
      box.appendChild(el("div", { class: "empty-note", text: "Canary is disabled in config. Engine health still reflects real request outcomes." }));
    }
    var grid = el("div", { class: "canary-grid" });
    function item(label, value) {
      var cell = el("div", { class: "canary-item" });
      cell.appendChild(el("span", { class: "metric-label", text: label }));
      cell.appendChild(el("span", { class: "metric-value", text: value }));
      return cell;
    }
    grid.appendChild(item("enabled", canary.enabled ? "yes" : "no"));
    grid.appendChild(item("runs", String(canary.runs != null ? canary.runs : 0)));
    grid.appendChild(item("interval", canary.interval_s != null ? fmtUptime(canary.interval_s) : "—"));
    grid.appendChild(item("last run", canary.last_run ? fmtRelative(canary.last_run) : "never"));
    grid.appendChild(item("last healthy", canary.last_healthy != null ? canary.last_healthy + " / " + (canary.last_total != null ? canary.last_total : "?") + " engines" : "—"));
    grid.appendChild(item("last duration", canary.last_duration_ms != null ? fmtLatency(canary.last_duration_ms) : "—"));
    box.appendChild(grid);
  }

  function renderEnginesFromHealth(health) {
    if (!health) return;
    $("eng-status").textContent = prettify(health.status || "—");
    var statusStat = $("eng-status").closest(".stat");
    if (statusStat) {
      statusStat.classList.remove("good", "bad", "warn");
      if (health.status === "ok") statusStat.classList.add("good");
      else if (health.status === "degraded") statusStat.classList.add("warn");
      else statusStat.classList.add("bad");
    }
    $("eng-db").textContent = "database " + (health.database || "—");
    $("eng-uptime").textContent = fmtUptime(health.uptime_seconds);
    var cache = health.cache || {};
    $("eng-cache").textContent = (cache.entries != null ? cache.entries : "—") + " entries";
    $("eng-version").textContent = "v" + (health.version || "—");

    var grid = $("engines-health");
    clear(grid);
    var engines = health.engines || {};
    var names = Object.keys(engines);
    if (!names.length) {
      grid.appendChild(el("div", { class: "empty-note", text: "No engine observations yet. The canary or the first searches will populate this." }));
    } else {
      names.forEach(function (name) { grid.appendChild(renderEngineHealthCard(name, engines[name])); });
    }
    renderCanary(health.canary);

    // Surface engines whose breaker just opened, once per open episode.
    names.forEach(function (name) {
      var info = engines[name] || {};
      var key = name + ":" + (info.last_failed_at || info.last_fail || "");
      if (info.state === "open" && !state.reportedOpen[key]) {
        state.reportedOpen[key] = true;
        if (!state.reportedOpen["__boot__"]) toast("Circuit breaker open for " + name + " — traffic falls back to other engines", "error");
      }
    });
    state.reportedOpen["__boot__"] = true;
  }

  function renderEngineRegistry(engines) {
    var box = $("engines-list");
    clear(box);
    $("engines-count").textContent = engines.length + " engine" + (engines.length === 1 ? "" : "s");
    if (!engines.length) {
      box.appendChild(el("div", { class: "empty-note", text: "No engines registered." }));
      return;
    }
    engines.forEach(function (engine) {
      var item = el("div", { class: "engine-item" });
      var head = el("div", { class: "engine-item-head" });
      head.appendChild(el("span", { class: "engine-item-name", text: engine.name || "engine" }));
      if (engine.default) head.appendChild(el("span", { class: "chip chip-private", text: "default" }));
      var health = engine.health || {};
      if (health.state) head.appendChild(el("span", { class: "chip " + (health.state === "open" ? "chip-bad" : health.state === "closed" ? "chip-ok" : ""), text: health.state }));
      item.appendChild(head);
      if (engine.description) item.appendChild(el("p", { class: "engine-desc", text: engine.description }));
      var types = el("div", { class: "engine-types" });
      (engine.types || []).forEach(function (t) { types.appendChild(el("span", { class: "type-chip", text: t })); });
      item.appendChild(types);
      box.appendChild(item);
    });
  }

  function loadEngines() {
    return Promise.all([api("/health"), api("/engines")]).then(function (results) {
      var health = results[0] || {};
      var data = results[1] || {};
      renderEnginesFromHealth(health);
      renderEngineRegistry(data.engines || []);
    }).catch(function (err) {
      var grid = $("engines-health");
      clear(grid);
      grid.appendChild(el("div", { class: "inline-error", text: "Could not load engine health: " + err.message }));
    });
  }

  // ─────────────────────────────── Health ───────────────────────────────

  function refreshHealth() {
    return api("/health").then(function (health) {
      var dot = $("conn-dot");
      var text = $("conn-text");
      dot.className = "conn-dot " + (health.status === "ok" ? "is-ok" : health.status === "degraded" ? "is-warn" : "is-bad");
      text.textContent = "Local · " + (health.status || "ready");
      var version = health.version || "";
      $("version-label").textContent = version ? "v" + version : "v—";
      $("brand-version").textContent = "Receipts" + (version ? " · v" + version : "");
      var engines = health.engines || {};
      var names = Object.keys(engines);
      var open = names.filter(function (n) { return engines[n] && engines[n].state === "open"; }).length;
      var pill = $("engine-pill");
      if (names.length) {
        pill.textContent = (names.length - open) + "/" + names.length + " engines ready";
        pill.className = "pill " + (open === 0 ? "pill-ok" : open === names.length ? "pill-bad" : "pill-warn");
      } else {
        pill.textContent = "offline-ready";
        pill.className = "pill";
      }
      if (state.view === "engines") renderEnginesFromHealth(health);
      return health;
    }).catch(function (err) {
      $("conn-dot").className = "conn-dot is-bad";
      $("conn-text").textContent = err.status === 401 ? "Auth required" : "Offline";
    });
  }

  // ─────────────────────────────── Views ────────────────────────────────

  function showView(view, skipLoad) {
    if (!VIEW_META[view]) view = "ask";
    state.view = view;
    document.querySelectorAll(".view").forEach(function (section) {
      section.classList.toggle("is-active", section.getAttribute("data-view") === view);
    });
    document.querySelectorAll(".nav-item").forEach(function (btn) {
      var active = btn.getAttribute("data-view") === view;
      btn.classList.toggle("is-active", active);
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    $("view-title").textContent = VIEW_META[view].title;
    $("view-subtitle").textContent = VIEW_META[view].subtitle;
    flash("");
    if (skipLoad) return;
    if (view === "collections") loadCollections();
    else if (view === "provenance") loadProvenance();
    else if (view === "engines") loadEngines();
    else if (view === "search") $("search-input").focus();
    else if (view === "ask") $("ask-input").focus();
    try { history.replaceState(null, "", "#" + view); } catch (e) { /* ignore */ }
  }

  // ──────────────────────────────── Theme ───────────────────────────────

  function applyTheme(theme) {
    var value = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", value);
    $("theme-toggle").textContent = value === "light" ? "Dark mode" : "Light mode";
    try { localStorage.setItem(THEME_STORAGE, value); } catch (e) { /* ignore */ }
  }

  function initTheme() {
    var stored = null;
    try { stored = localStorage.getItem(THEME_STORAGE); } catch (e) { /* ignore */ }
    applyTheme(stored || "dark");
    $("theme-toggle").addEventListener("click", function () {
      var current = document.documentElement.getAttribute("data-theme");
      applyTheme(current === "light" ? "dark" : "light");
    });
  }

  // ──────────────────────────────── Init ────────────────────────────────

  function init() {
    initTheme();

    document.querySelectorAll(".nav-item").forEach(function (btn) {
      btn.addEventListener("click", function () { showView(btn.getAttribute("data-view")); });
    });
    $("refresh-history").addEventListener("click", function () {
      refreshHistory().then(function () { toast("Receipt history refreshed"); });
    });
    $("engines-refresh").addEventListener("click", function () { loadEngines().then(function () { toast("Engine health refreshed"); }); });

    // Downloads that need the Authorization header when auth is enabled.
    document.addEventListener("click", function (ev) {
      var anchor = ev.target && ev.target.closest ? ev.target.closest("a[download]") : null;
      if (!anchor) return;
      var href = anchor.getAttribute("href") || "";
      if (href.indexOf("/provenance/") !== 0 && href.indexOf("/receipts/") !== 0) return;
      ev.preventDefault();
      downloadWithAuth(href, anchor.getAttribute("download") || undefined);
    });

    // API key box
    var keyInput = $("api-key-input");
    keyInput.value = apiKey();
    $("api-key-save").addEventListener("click", function () {
      var value = keyInput.value.trim();
      setApiKey(value);
      toast(value ? "API key set for this tab" : "API key cleared", "success");
      refreshHealth();
      refreshSummary();
      refreshHistory();
      if (state.view === "collections") loadCollections();
      else if (state.view === "provenance") loadProvenance();
      else if (state.view === "engines") loadEngines();
    });
    keyInput.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") { ev.preventDefault(); $("api-key-save").click(); }
    });

    initAsk();
    initSearch();
    initCollections();
    initProvenance();
    updateIngestMode();

    // Boot
    refreshHealth();
    refreshSummary().then(function () { if (state.view === "provenance") loadProvenance(); });
    refreshHistory();

    var initial = (window.location.hash || "").replace(/^#/, "");
    if (VIEW_META[initial] && initial !== "ask") showView(initial);
    else $("ask-input").focus();

    // Periodic lightweight refresh: connection dot every 30s, history on ask.
    setInterval(function () {
      if (document.hidden) return;
      refreshHealth();
      if (state.view === "ask") refreshHistory();
    }, 30000);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
