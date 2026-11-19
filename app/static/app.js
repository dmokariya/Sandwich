(function () {
  "use strict";

  var telemetry = null;
  var snapshotState = "POWER_OFF";
  var lastBreakOpen = false;
  var lastDashboard = null;

  function byId(id) { return document.getElementById(id); }

  function text(id, value) {
    var node = byId(id);
    if (node) { node.textContent = value == null ? "—" : String(value); }
  }

  function showMessage(message, kind) {
    var node = byId("action-message");
    if (!node) { return; }
    node.textContent = message || "";
    node.className = "alert" + (kind ? " " + kind : "") + (message ? "" : " hidden");
  }

  function api(path, options) {
    return fetch(path, Object.assign({ cache: "no-store" }, options || {}))
      .then(function (response) {
        return response.json().then(function (body) {
          if (!response.ok) {
            throw new Error(body.error || body.detail || ("HTTP " + response.status));
          }
          return body;
        });
      });
  }

  function renderRegime(regime) {
    var id = regime && regime.regime_id ? regime.regime_id : "";
    var badge = byId("regime-badge");
    if (badge) {
      badge.setAttribute("data-regime", id);
      badge.textContent = id || "INSUFFICIENT_DATA";
    }
    text("regime-label", id || "INSUFFICIENT_DATA");
    drawGauge("adx", regime && regime.adx != null ? Number(regime.adx) : null);
    drawGauge("bbw", regime && regime.bbw_percentile != null ? Number(regime.bbw_percentile) : null);
  }

  function drawGauge(name, value) {
    var arc = byId(name + "-arc");
    var needle = byId(name + "-needle");
    if (value == null || !isFinite(value)) {
      text(name + "-value", "—");
      if (arc) {
        arc.style.strokeDasharray = "0 999";
        arc.style.opacity = "0";
      }
      if (needle) { needle.style.opacity = "0"; }
      return;
    }
    var ratio = Math.max(0, Math.min(1, value / 100));
    var length = 251;
    if (arc) {
      arc.style.opacity = "1";
      arc.style.strokeDasharray = (length * ratio) + " " + length;
    }
    if (needle) {
      needle.style.opacity = "1";
      needle.style.transform = "rotate(" + (-90 + ratio * 180) + "deg)";
    }
    text(name + "-value", value.toFixed(1));
  }

  function renderSnapshot(snap) {
    var current = snap.state || {};
    var appState = current.app_power_state || "POWER_OFF";
    snapshotState = appState;
    text("metric-state", appState);
    text("state-pill", appState);
    text("metric-workers", current.workers != null ? current.workers + " active" : "—");
    var pragmas = snap.pragmas || {};
    text("metric-durability", pragmas.journal_mode && pragmas.synchronous
      ? String(pragmas.journal_mode).toUpperCase() + " / " + pragmas.synchronous
      : "—");
    text("metric-buckets", snap.counts ? snap.counts.buckets : "—");
    text("risk-integrity", (snap.integrity && snap.integrity.ok) ? "PASS" : "FAIL");
    text("risk-audit", snap.counts ? snap.counts.audit_events : "—");
    text("risk-ledger", snap.counts ? snap.counts.ledger_entries : "—");
    text("backup-path", snap.backup_dir || "—");
    text("clock-pill", "UTC " + (snap.generated_at || "—"));
    var dot = byId("status-dot");
    if (dot) { dot.className = "status-dot" + (appState === "POWER_OFF" ? " off" : ""); }
    var pill = byId("integrity-pill");
    if (pill) {
      pill.textContent = "INTEGRITY " + ((snap.integrity && snap.integrity.ok) ? "PASS" : "FAIL");
      pill.className = "pill " + ((snap.integrity && snap.integrity.ok) ? "live" : "crimson");
    }
    document.querySelectorAll(".power-btn").forEach(function (button) {
      button.classList.toggle("active", button.getAttribute("data-target") === appState);
    });
    renderRegime(snap.regime);

    var facts = [
      ["Port", snap.port],
      ["State", appState],
      ["Open positions", snap.counts ? snap.counts.positions_active : "—"],
      ["Ledger buckets", snap.counts ? snap.counts.buckets : "—"],
      ["Snapshot", snap.generated_at]
    ];
    fillTable("facts-body", facts);
    fillTable("system-body", [
      ["App", snap.app], ["Mode", snap.mode], ["Version", snap.version],
      ["Integrity checked", snap.integrity ? snap.integrity.checked : "—"],
      ["Backup root", snap.backup_dir]
    ]);

    if (appState === "TAKE_BREAK" && !lastBreakOpen) {
      showBreakModal();
    } else if (appState !== "TAKE_BREAK") {
      hideBreakModal();
    }
  }

  function fillTable(id, rows) {
    var body = byId(id);
    if (!body) { return; }
    body.textContent = "";
    rows.forEach(function (row) {
      var tr = document.createElement("tr");
      row.forEach(function (value) {
        var td = document.createElement("td");
        td.textContent = value == null ? "—" : String(value);
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  function renderBuckets(buckets) {
    var grid = byId("bucket-grid");
    if (!grid) { return; }
    grid.textContent = "";
    text("matrix-count", buckets.length + " buckets");
    buckets.forEach(function (bucket) {
      var cell = document.createElement("div");
      cell.className = "bucket";
      cell.setAttribute("data-strategy", bucket.strategy_id);
      cell.setAttribute("data-regime", bucket.regime_id);
      var score = Number(bucket.score || 0);
      cell.setAttribute("data-score", score > 0 ? "positive" : (score < 0 ? "negative" : "zero"));
      cell.title = bucket.strategy_id + " / " + bucket.regime_id +
        "\nn=" + bucket.n + "  LCB=" + (bucket.lcb == null ? "INSUFFICIENT_SAMPLE" : bucket.lcb) +
        "\nlast R=" + (bucket.last_r == null ? "—" : bucket.last_r);
      var idLine = document.createElement("div");
      idLine.className = "mono";
      idLine.textContent = bucket.strategy_id.replace("STRAT-", "S") + "/" + bucket.regime_id;
      var scoreLine = document.createElement("div");
      scoreLine.className = "score";
      scoreLine.textContent = String(score);
      var counterLine = document.createElement("div");
      counterLine.className = "faint";
      counterLine.textContent = "W" + bucket.wins + " · L" + bucket.losses;
      cell.appendChild(idLine);
      cell.appendChild(scoreLine);
      cell.appendChild(counterLine);
      grid.appendChild(cell);
    });
  }

  function formatMicro(value) {
    if (value == null || value === "") { return "—"; }
    var number = Number(value);
    if (!isFinite(number)) { return String(value); }
    var text = (number / 1000000).toFixed(6);
    return text.replace(/\.?0+$/, "");
  }

  function renderPositions(positions) {
    text("position-count", positions.length);
    var body = byId("positions-body");
    if (!body) { return; }
    body.textContent = "";
    positions.forEach(function (row) {
      var tr = document.createElement("tr");
      [row.reference, row.strategy_id, row.option_type, row.underlying,
       row.status, row.quantity, formatMicro(row.entry_price_micro_usdt)].forEach(function (value) {
        var td = document.createElement("td");
        td.textContent = value == null ? "—" : String(value);
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  function renderChain(payload) {
    var rows = (payload && payload.strikes) || [];
    text("chain-status", payload && payload.expiry_at
      ? (payload.status + " · " + payload.expiry_at)
      : (payload && payload.status) || "NO LIVE FEED");
    var empty = byId("chain-empty");
    if (empty) { empty.classList.toggle("hidden", rows.length > 0); }

    var maxSize = 1;
    rows.forEach(function (row) {
      ["call_bid_size", "call_ask_size", "put_bid_size", "put_ask_size"].forEach(function (key) {
        maxSize = Math.max(maxSize, Number(row[key] || 0));
      });
    });

    var body = byId("chain-body");
    if (!body) { return; }
    body.textContent = "";
    rows.forEach(function (row) {
      var tr = document.createElement("tr");
      var cells = [
        ["call", "bid", row.call_bid, row.call_bid_size],
        ["call", "ask", row.call_ask, row.call_ask_size],
        ["strike", "strike", row.strike, 0],
        ["put", "bid", row.put_bid, row.put_bid_size],
        ["put", "ask", row.put_ask, row.put_ask_size]
      ];
      cells.forEach(function (spec) {
        var td = document.createElement("td");
        if (spec[0] === "strike") {
          td.className = "strike";
          td.textContent = spec[2] == null ? "—" : String(spec[2]);
        } else {
          td.className = "quote " + spec[0] + " " + spec[1];
          var depth = document.createElement("span");
          depth.className = "depth";
          var size = Number(spec[3] || 0);
          depth.style.setProperty("--depth", Math.round((size / maxSize) * 100) + "%");
          var px = document.createElement("span");
          px.className = "px";
          px.textContent = spec[2] == null ? "—" : String(spec[2]);
          var vol = document.createElement("span");
          vol.className = "vol";
          vol.textContent = size ? String(size) : "";
          td.appendChild(depth);
          td.appendChild(px);
          td.appendChild(vol);
        }
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  function applyDashboard(payload) {
    lastDashboard = payload;
    renderSnapshot(payload.snapshot || {});
    renderBuckets(payload.buckets || []);
    renderPositions(payload.positions || []);
    renderChain(payload.chain || {});
    if (snapshotState !== "POWER_OFF" && !telemetry) {
      connectTelemetry();
    }
  }

  function refresh() {
    return api("/api/dashboard")
      .then(applyDashboard)
      .catch(function (error) {
        return api("/api/snapshot").then(function (snapshot) {
          renderSnapshot(snapshot);
          showMessage("Partial dashboard read: " + error.message, "danger");
        });
      });
  }

  function setState(target) {
    showMessage("Requesting " + target + "…", "");
    return api("/api/state", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: target })
    }).then(function () {
      showMessage("State accepted: " + target, "ok");
      return refresh();
    }).catch(function (error) {
      showMessage("Refused: " + error.message, "danger");
    });
  }

  function makeRow(position) {
    var row = document.createElement("div");
    row.className = "disposition-row";
    var name = document.createElement("span");
    name.className = "mono";
    name.textContent = position.reference + " · " + position.option_type + " " + position.underlying;
    var select = document.createElement("select");
    [["EXIT_NOW", "EXIT_NOW"],
     ["CONTINUE_AUTO_MANAGEMENT", "CONTINUE_AUTO_MANAGEMENT"],
     ["TRANSFER_TO_MANUAL", "TRANSFER_TO_MANUAL"]].forEach(function (option) {
      var item = document.createElement("option");
      item.value = option[0];
      item.textContent = option[1];
      select.appendChild(item);
    });
    row.appendChild(name);
    row.appendChild(select);
    return row;
  }

  function showBreakModal() {
    var modal = byId("break-modal");
    var list = byId("disposition-list");
    if (!modal || !list) { return; }
    var positions = (lastDashboard && lastDashboard.positions) || [];
    list.textContent = "";
    positions.forEach(function (position) { list.appendChild(makeRow(position)); });
    if (!positions.length) {
      modal.classList.add("open");
      lastBreakOpen = true;
      return;
    }
    modal.classList.add("open");
    lastBreakOpen = true;
  }

  function hideBreakModal() {
    var modal = byId("break-modal");
    if (modal) { modal.classList.remove("open"); }
    lastBreakOpen = false;
  }

  function connectTelemetry() {
    if (telemetry || !window.EventSource) {
      if (!window.EventSource) { text("telemetry-state", "SSE unavailable"); }
      return;
    }
    telemetry = new EventSource("/api/telemetry");
    telemetry.addEventListener("dashboard", function (event) {
      try {
        applyDashboard(JSON.parse(event.data));
        text("telemetry-state", "SSE live");
      } catch (error) {
        text("telemetry-state", "SSE parse error");
      }
    });
    telemetry.addEventListener("close", function () {
      text("telemetry-state", "SSE idle / POWER_OFF");
      if (telemetry) { telemetry.close(); telemetry = null; }
    });
    telemetry.onerror = function () {
      text("telemetry-state", "SSE offline");
      if (telemetry) { telemetry.close(); telemetry = null; }
    };
  }

  function bindTabs() {
    document.querySelectorAll(".nav button").forEach(function (button) {
      button.addEventListener("click", function () {
        var target = button.getAttribute("data-tab");
        document.querySelectorAll(".nav button").forEach(function (item) {
          item.classList.toggle("active", item === button);
        });
        document.querySelectorAll(".tab").forEach(function (section) {
          section.classList.toggle("active", section.id === "tab-" + target);
        });
      });
    });
  }

  function bindPower() {
    document.querySelectorAll(".power-btn").forEach(function (button) {
      button.addEventListener("click", function () {
        setState(button.getAttribute("data-target"));
      });
    });
  }

  function bindControls() {
    var refreshButton = byId("refresh-button");
    if (refreshButton) {
      refreshButton.addEventListener("click", function () { refresh(); });
    }
    var cancel = byId("break-cancel");
    if (cancel) {
      cancel.addEventListener("click", function () {
        hideBreakModal();
        setState("POWER_ON");
      });
    }
    var apply = byId("break-apply");
    if (apply) {
      apply.addEventListener("click", function () {
        showMessage("Disposition persistence awaits decision E11.", "danger");
      });
    }
  }

  bindTabs();
  bindPower();
  bindControls();
  refresh().then(connectTelemetry);
}());
