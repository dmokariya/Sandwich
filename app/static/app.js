(function () {
  "use strict";

  var telemetry = null;
  var snapshotState = "POWER_OFF";
  var lastBreakOpen = false;
  var lastDashboard = null;
  var lastIo = null;
  var lastEventId = 0;
  var eventsSeen = false;
  var countdownTimer = null;

  function byId(id) { return document.getElementById(id); }

  function text(id, value) {
    var node = byId(id);
    if (node) { node.textContent = value == null ? "—" : String(value); }
  }

  function exactMicro(value) {
    if (value == null || value === "") { return "—"; }
    var raw = String(value);
    var negative = raw.charAt(0) === "-";
    if (negative) { raw = raw.slice(1); }
    if (!/^[0-9]+$/.test(raw)) { return "—"; }
    while (raw.length < 7) { raw = "0" + raw; }
    var whole = raw.slice(0, raw.length - 6);
    var fraction = raw.slice(raw.length - 6).replace(/0+$/, "");
    return (negative ? "-" : "") + whole + (fraction ? "." + fraction : "");
  }

  function setStatus(id, value, tone) {
    var node = byId(id);
    if (!node) { return; }
    node.textContent = value == null ? "—" : String(value);
    node.className = "tb-v" + (tone ? " " + tone : "");
  }

  function flashIo(value) {
    if (value == null) { return; }
    if (lastIo !== null && value !== lastIo) {
      var diode = byId("tb-diode");
      if (diode) {
        diode.classList.remove("active");
        void diode.offsetWidth;
        diode.classList.add("active");
      }
    }
    lastIo = value;
  }

  function startCountdown(payload) {
    if (countdownTimer) {
      window.clearTimeout(countdownTimer);
      countdownTimer = null;
    }
    var scan = payload.scan || {};
    var power = (payload.engine || {}).power || snapshotState;
    if (power === "POWER_OFF") {
      text("tb-scan-left", " (—)");
      return;
    }
    if (scan.state === "EVALUATING") {
      text("tb-scan-left", "");
      return;
    }
    var base = Number(scan.seconds_left);
    if (!isFinite(base)) {
      text("tb-scan-left", " (—)");
      return;
    }
    var startedAt = Date.now();
    function tick() {
      if (snapshotState === "POWER_OFF") {
        countdownTimer = null;
        return;
      }
      var elapsed = Math.floor((Date.now() - startedAt) / 1000);
      var left = Math.max(0, base - elapsed);
      text("tb-scan-left", " (" + left + "s)");
      countdownTimer = window.setTimeout(tick, 1000);
    }
    tick();
  }

  function renderTelemetry(payload) {
    if (!payload) { return; }
    var engine = payload.engine || {};
    var feed = payload.feed || {};
    var ring = payload.ring || {};
    var scan = payload.scan || {};
    var caps = payload.caps || {};
    var power = engine.power || snapshotState;

    setStatus("tb-power", power === "POWER_OFF" ? "OFF" : "ON",
      power === "POWER_OFF" ? "bad" : "ok");
    var powerNode = byId("tb-power");
    if (powerNode) { powerNode.title = power; }
    var autoText = (power === "AUTOTRADER_RUNNING") ? "ON"
      : (power === "TAKE_BREAK" ? "BREAK" : "OFF");
    setStatus("tb-auto", autoText,
      autoText === "ON" ? "ok" : (autoText === "BREAK" ? "warn" : "bad"));
    text("tb-balance", engine.paper_balance_text != null
      ? engine.paper_balance_text
      : exactMicro(engine.paper_balance_micro_usdt));

    var ws = feed.status || "OFFLINE";
    setStatus("tb-ws", ws, ws === "CONNECTED" ? "ok"
      : (ws === "OFFLINE" ? "muted" : "warn"));
    text("tb-pulse", feed.pulse == null ? 0 : feed.pulse);
    text("tb-latency", feed.latency_ms == null ? "—" : feed.latency_ms);

    text("tb-btc", ring.btc_bars == null ? 0 : ring.btc_bars);
    text("tb-eth", ring.eth_bars == null ? 0 : ring.eth_bars);
    text("tb-sol", ring.sol_bars == null ? 0 : ring.sol_bars);
    text("tb-xrp", ring.xrp_bars == null ? 0 : ring.xrp_bars);
    setStatus("tb-warmup", ring.warmup || "PENDING",
      ring.warmup === "SATISFIED" ? "ok" : "warn");

    var evaluating = scan.state === "EVALUATING";
    setStatus("tb-scan", evaluating ? "EVALUATING 5m BAR..." : "IDLE",
      evaluating ? "info" : "muted");
    setStatus("tb-regime", scan.regime_id || scan.regime_code || "—",
      scan.regime_id ? "info" : (scan.regime_code ? "warn" : "muted"));

    text("tb-active", caps.open_positions == null ? 0 : caps.open_positions);
    text("tb-active-limit", caps.open_positions_limit == null
      ? "—" : caps.open_positions_limit);
    text("tb-daily", caps.daily_trades == null ? 0 : caps.daily_trades);
    text("tb-daily-limit", caps.daily_limit == null ? "—" : caps.daily_limit);
    text("tb-vega", caps.net_vega_text == null ? "—" : caps.net_vega_text);
    text("tb-vega-cap", caps.vega_cap_text || "5.0");

    flashIo(feed.io);
    startCountdown(payload);
    renderFunnel(payload.funnel);
    renderAssessments(scan);
  }

  var FUNNEL_ROWS = [
    ["candles_evaluated", "Candles evaluated"],
    ["bullish_opportunities", "Bullish"],
    ["bearish_opportunities", "Bearish"],
    ["strategy_signals", "Strategy signals"],
    ["candidates_constructed", "Candidates built"],
    ["rejected_contract_selection", "Contract rejects"],
    ["rejected_liquidity", "Liquidity rejects"],
    ["rejected_sentinel", "Sentinel rejects"],
    ["rejected_duplicate_signal", "Duplicate signals"],
    ["paper_entries", "Paper entries"],
    ["positions_closed", "Positions closed"],
    ["wins", "Wins"],
    ["losses", "Losses"],
    ["scratches", "Scratches"],
    ["promotions", "Promotions"],
    ["demotions", "Demotions"]
  ];

  function metricCard(label, value) {
    var card = document.createElement("div");
    card.className = "card";
    var head = document.createElement("div");
    head.className = "metric-label";
    head.textContent = label;
    var body = document.createElement("div");
    body.className = "metric-value";
    body.textContent = value == null ? "0" : String(value);
    card.appendChild(head);
    card.appendChild(body);
    return card;
  }

  function renderFunnel(funnel) {
    var grid = byId("funnel-grid");
    if (!grid || !funnel) { return; }
    while (grid.firstChild) { grid.removeChild(grid.firstChild); }
    FUNNEL_ROWS.forEach(function (row) {
      grid.appendChild(metricCard(row[1], funnel[row[0]] || 0));
    });
    text("funnel-day", funnel.ist_date || "—");
    var body = byId("funnel-rejections");
    var rejections = funnel.rejections || [];
    text("rejection-count", rejections.length);
    if (body) {
      while (body.firstChild) { body.removeChild(body.firstChild); }
      rejections.slice(0, 40).forEach(function (item) {
        var tr = document.createElement("tr");
        [item.stage, item.reason, item.count].forEach(function (value) {
          var td = document.createElement("td");
          td.textContent = value == null ? "—" : String(value);
          tr.appendChild(td);
        });
        body.appendChild(tr);
      });
    }
  }

  function renderAssessments(scan) {
    var grid = byId("assessment-grid");
    if (!grid || !scan) { return; }
    while (grid.firstChild) { grid.removeChild(grid.firstChild); }
    var underlyings = scan.underlyings || {};
    Object.keys(underlyings).forEach(function (key) {
      var item = underlyings[key] || {};
      var assessment = item.assessment || {};
      var card = document.createElement("div");
      card.className = "card";
      card.setAttribute("data-state", assessment.state || "");
      var head = document.createElement("div");
      head.className = "card-header";
      var title = document.createElement("span");
      title.className = "card-title";
      title.textContent = key + " · " + (item.regime_id || "—");
      var pill = document.createElement("span");
      pill.className = "pill";
      pill.textContent = (assessment.state || "INSUFFICIENT_DATA") +
        " " + (assessment.confidence == null ? "" : assessment.confidence);
      head.appendChild(title);
      head.appendChild(pill);
      card.appendChild(head);
      var list = document.createElement("ul");
      list.className = "obs-list";
      (assessment.observations || []).slice(0, 4).forEach(function (obs) {
        var li = document.createElement("li");
        li.textContent = (obs.weight > 0 ? "+" : "") + obs.weight +
          " " + obs.name + " — " + obs.detail;
        list.appendChild(li);
      });
      card.appendChild(list);
      var meta = document.createElement("div");
      meta.className = "faint";
      meta.textContent = "bars " + (item.bars == null ? 0 : item.bars) +
        " · " + (item.regime_name || "—");
      card.appendChild(meta);
      grid.appendChild(card);
    });
  }

  function renderCapabilities(capabilities) {
    var body = byId("capability-body");
    if (!body || !capabilities) { return; }
    text("capability-count", capabilities.length);
    while (body.firstChild) { body.removeChild(body.firstChild); }
    capabilities.forEach(function (item) {
      var tr = document.createElement("tr");
      [item.instrument_class, item.underlying, item.quote_currency,
        item.status].forEach(function (value) {
        var td = document.createElement("td");
        td.textContent = value == null ? "—" : String(value);
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  function showToast(event) {
    var stack = byId("toast-stack");
    if (!stack) { return; }
    while (stack.children.length >= 5) {
      stack.removeChild(stack.firstChild);
    }
    var node = document.createElement("div");
    node.className = "toast";
    node.setAttribute("data-accent", event.accent || "cyan");

    var head = document.createElement("div");
    head.className = "toast-head";
    var kind = document.createElement("span");
    kind.className = "toast-kind";
    kind.textContent = String(event.kind || "telemetry").toUpperCase();
    var stamp = document.createElement("span");
    stamp.className = "toast-time";
    stamp.textContent = event.at ? String(event.at).slice(11, 19) + " UTC" : "";
    head.appendChild(kind);
    head.appendChild(stamp);

    var message = document.createElement("div");
    message.className = "toast-message";
    message.textContent = event.message || "";

    var close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.textContent = "×";
    close.setAttribute("aria-label", "Dismiss notification");

    node.appendChild(head);
    node.appendChild(message);
    node.appendChild(close);

    var dismissed = false;
    function dismiss() {
      if (dismissed || !node.parentNode) { return; }
      dismissed = true;
      node.classList.add("leaving");
      window.setTimeout(function () {
        if (node.parentNode) { node.parentNode.removeChild(node); }
      }, 180);
    }
    close.addEventListener("click", function (clickEvent) {
      clickEvent.stopPropagation();
      dismiss();
    });
    node.addEventListener("click", dismiss);

    stack.appendChild(node);
    window.setTimeout(dismiss, 6500);
  }

  function drainEvents(events) {
    if (!events || !events.length) { return; }
    var newest = Number(events[events.length - 1].id) || 0;
    if (newest < lastEventId) {
      lastEventId = 0;
      eventsSeen = false;
    }
    if (!eventsSeen) {
      eventsSeen = true;
      events.slice(-3).forEach(showToast);
      lastEventId = newest;
      return;
    }
    events.forEach(function (event) {
      if (!event || typeof event.id !== "number" || event.id <= lastEventId) {
        return;
      }
      lastEventId = event.id;
      showToast(event);
    });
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
    var diagnostic = (regime && regime.diagnostic) || null;
    var label = id || (diagnostic && diagnostic.code) || "INSUFFICIENT_DATA";
    var badge = byId("regime-badge");
    if (badge) {
      badge.setAttribute("data-regime", id);
      badge.setAttribute("data-diagnostic", diagnostic ? diagnostic.code : "");
      badge.textContent = label;
    }
    text("regime-label", label);
    var hint = byId("regime-hint");
    if (hint) {
      if (!id && diagnostic && diagnostic.detail) {
        var missing = diagnostic.missing && diagnostic.missing.length
          ? " Missing: " + diagnostic.missing.join(", ") + "."
          : "";
        hint.textContent = diagnostic.detail + missing +
          (diagnostic.action ? " " + diagnostic.action : "");
        hint.hidden = false;
      } else {
        hint.textContent = "";
        hint.hidden = true;
      }
    }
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
    text("state-pill", appState === "AUTOTRADER_RUNNING"
      ? "AUTOTRADER ON" : appState);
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
        "\nlast R=" + (bucket.last_r == null ? "—" : bucket.last_r) +
        "\npromotions=" + bucket.promotions + "  demotions=" + bucket.demotions;
      var idLine = document.createElement("div");
      idLine.className = "mono";
      idLine.textContent = bucket.strategy_id.replace("STRAT-", "S") + "/" + bucket.regime_id;
      var scoreLine = document.createElement("div");
      scoreLine.className = "score";
      scoreLine.textContent = String(score);
      var counterLine = document.createElement("div");
      counterLine.className = "faint";
      counterLine.textContent = "W" + bucket.wins + "/10 · L" + bucket.losses + "/10";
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

  function formatCompactMicro(value) {
    if (value == null || value === "") { return "—"; }
    var number = Number(value) / 1000000;
    if (!isFinite(number)) { return String(value); }
    if (Math.abs(number) >= 1000000) { return (number / 1000000).toFixed(2) + "M"; }
    if (Math.abs(number) >= 1000) { return (number / 1000).toFixed(1) + "k"; }
    return number.toFixed(2);
  }

  function formatDuration(seconds) {
    if (seconds == null || !isFinite(Number(seconds))) { return "—"; }
    var total = Math.max(0, Math.round(Number(seconds)));
    var hours = Math.floor(total / 3600);
    var minutes = Math.floor((total % 3600) / 60);
    var secs = total % 60;
    if (hours) { return hours + "h " + minutes + "m"; }
    if (minutes) { return minutes + "m " + (secs < 10 ? "0" : "") + secs + "s"; }
    return secs + "s";
  }

  function formatRateE8(value) {
    if (value == null) { return "—"; }
    var number = Number(value);
    if (!isFinite(number)) { return String(value); }
    return (number / 1000000).toFixed(4) + "%";
  }

  function formatWhen(value) {
    if (!value) { return "—"; }
    return String(value).slice(0, 19).replace("T", " ");
  }

  function ledgerAmount(row) {
    if (row.currency === "INR" && row.amount_paise != null) {
      return "₹" + (Number(row.amount_paise) / 100).toFixed(2);
    }
    return formatMicro(row.amount_micro_usdt) + " USDT";
  }

  function formatPaise(value) {
    if (value == null || value === "") { return "—"; }
    var raw = String(value);
    var negative = raw.charAt(0) === "-";
    if (negative) { raw = raw.slice(1); }
    if (!/^[0-9]+$/.test(raw)) { return "—"; }
    while (raw.length < 3) { raw = "0" + raw; }
    var whole = raw.slice(0, raw.length - 2);
    var fraction = raw.slice(raw.length - 2);
    return (negative ? "-" : "") + whole + "." + fraction;
  }

  function formatAtomic(units, currency) {
    if (units == null || units === "") { return "—"; }
    var code = String(currency || "").toUpperCase();
    if (code === "INR") { return "₹" + formatPaise(units); }
    if (code === "USDT" || code === "USD" || code === "USDC" ||
        code === "FDUSD") {
      return exactMicro(units) + " " + code;
    }
    var raw = String(units);
    var negative = raw.charAt(0) === "-";
    if (negative) { raw = raw.slice(1); }
    if (!/^[0-9]+$/.test(raw)) { return "—"; }
    while (raw.length < 9) { raw = "0" + raw; }
    var whole = raw.slice(0, raw.length - 8);
    var fraction = raw.slice(raw.length - 8).replace(/0+$/, "");
    return (negative ? "-" : "") + whole +
      (fraction ? "." + fraction : "") + " " + code;
  }

  function walletAmount(row) {
    var code = String(row.currency || "").toUpperCase();
    var value = row.delta_units;
    if (code === "INR") {
      return formatPaise(value) + " INR";
    }
    if (code === "USDT" || code === "USD" || code === "USDC" ||
        code === "FDUSD") {
      return exactMicro(value) + " " + code;
    }
    return formatAtomic(value, code);
  }

  function renderWallet(payload) {
    var wallet = payload || {};
    var recon = wallet.reconciliation || {};
    var ok = recon.reconciled === true;
    var pill = byId("recon-pill");
    if (pill) {
      pill.textContent = ok ? "RECONCILED" : "MISMATCH";
      pill.className = "pill " + (ok ? "live" : "crimson");
    }
    var micro = function (value) {
      return value == null ? "—" : formatMicro(value) + " USDT";
    };
    var paise = function (value) {
      return value == null ? "—" : formatPaise(value) + " INR";
    };
    var issues = (recon.ledger_issues || []).length;
    var missing = (recon.marks_missing || []);
    fillTable("wallet-recon-body", [
      ["USDT wallets", micro(recon.usdt_cash_micro_usdt)],
      ["INR wallet", paise(recon.inr_cash_paise)],
      ["Wallet cash (NAV)", micro(recon.wallet_cash_micro_usdt)],
      ["Legacy USDT mirror", micro(recon.account_cash_micro_usdt)],
      ["USDT difference", micro(recon.account_difference_micro_usdt)],
      ["Legacy INR mirror", paise(recon.account_inr_paise)],
      ["INR difference", paise(recon.account_inr_difference_paise)],
      ["Initial capital", micro(recon.initial_capital_micro_usdt)],
      ["Realised P&L", micro(recon.realised_pnl_micro_usdt)],
      ["Closed-position P&L", micro(recon.closed_position_pnl_micro_usdt)],
      ["TDS reserve", micro(recon.tds_reserved_micro_usdt)],
      ["Open unrealised", micro(recon.unrealised_contribution_micro_usdt)],
      ["Open spot inventory", micro(recon.open_spot_inventory_micro_usdt)],
      ["Open entry costs", micro(recon.open_position_entry_fees_micro_usdt)],
      ["Open funding", micro(recon.open_funding_micro_usdt)],
      ["NAV", micro(recon.nav_micro_usdt)],
      ["Expected NAV", micro(recon.expected_nav_micro_usdt)],
      ["NAV difference", micro(recon.nav_difference_micro_usdt)],
      ["Missing marks", missing.length ? missing.join(", ") : "none"],
      ["Duplicate scores", recon.duplicate_scores == null
        ? "—" : recon.duplicate_scores],
      ["Ledger issues", issues]
    ]);

    var balances = wallet.balances || [];
    text("wallet-count", balances.length);
    fillTable("wallet-balances-body", balances.map(function (row) {
      return [row.exchange, row.currency, formatAtomic(row.holding_units,
        row.currency), formatAtomic(row.available_units, row.currency)];
    }));

    var ledger = wallet.ledger || [];
    text("wallet-ledger-count", ledger.length);
    fillTable("wallet-ledger-body", ledger.map(function (row) {
      return [row.entry_type, row.exchange + ":" + row.currency,
        walletAmount(row), formatAtomic(row.units_after, row.currency),
        row.reference || "—", formatWhen(row.created_at)];
    }));
  }

  function renderFeedScopes(telemetryPayload) {
    var feed = (telemetryPayload && telemetryPayload.feed) || {};
    var scope = feed.subscriptions || {};
    var channels = scope.channels || {};
    var purposes = {
      "v2/ticker": "Ticker quotes, scan and fallback books",
      "l2_updates": "Depth for execution-critical symbols",
      "candlestick_5m": "Closed five-minute bars"
    };
    fillTable("feed-scope-body", Object.keys(channels).sort().map(function (name) {
      return [name, channels[name], purposes[name] || "—"];
    }));
    var pill = byId("feed-scope-pill");
    if (pill) {
      pill.textContent = "L2 " + (scope.l2_symbols == null ? "—" : scope.l2_symbols) +
        " / TICKER " + (scope.ticker_symbols == null ? "—" : scope.ticker_symbols);
    }
  }

  function renderPositions(positions) {
    text("position-count", positions.length);
    var body = byId("positions-body");
    if (!body) { return; }
    body.textContent = "";
    positions.forEach(function (row) {
      var tr = document.createElement("tr");
      var windowInfo = row.window || {};
      var entry = row.native_inr
        ? formatPaise(row.entry_price_paise) + " INR"
        : formatMicro(row.entry_price_micro_usdt) + " USDT";
      var leg = row.native_inr
        ? (row.instrument_class || "SPOT") + " · INR"
        : row.option_type;
      var cells = [
        row.reference, row.strategy_id, leg, row.underlying,
        row.status, row.quantity, entry
      ];
      cells.forEach(function (value) {
        var td = document.createElement("td");
        td.textContent = value == null ? "—" : String(value);
        tr.appendChild(td);
      });
      var exitCell = document.createElement("td");
      if (windowInfo.exit_at_utc) {
        var countdown = document.createElement("span");
        countdown.setAttribute("data-exit-at", windowInfo.exit_at_utc);
        countdown.textContent = formatDuration(windowInfo.seconds_to_exit);
        exitCell.appendChild(countdown);
        var rule = document.createElement("span");
        rule.className = "faint";
        rule.textContent = " · " + windowInfo.exit_rule;
        exitCell.appendChild(rule);
      } else {
        exitCell.textContent = "—";
      }
      tr.appendChild(exitCell);
      var planCell = document.createElement("td");
      planCell.textContent = formatMicro(windowInfo.r_plan_micro_usdt) + " USDT";
      tr.appendChild(planCell);
      var costCell = document.createElement("td");
      costCell.textContent = formatMicro(row.fees_micro_usdt) + " / " +
        formatMicro(row.funding_micro_usdt);
      tr.appendChild(costCell);
      body.appendChild(tr);
    });
    startExitCountdown();
  }

  var exitTimer = null;

  function startExitCountdown() {
    if (exitTimer) {
      window.clearTimeout(exitTimer);
      exitTimer = null;
    }
    if (snapshotState === "POWER_OFF") { return; }
    var nodes = document.querySelectorAll("[data-exit-at]");
    if (!nodes.length) { return; }
    function tick() {
      if (snapshotState === "POWER_OFF") {
        exitTimer = null;
        return;
      }
      var nowMs = Date.now();
      nodes.forEach(function (node) {
        var at = Date.parse(node.getAttribute("data-exit-at"));
        if (!isFinite(at)) { return; }
        node.textContent = formatDuration(Math.round((at - nowMs) / 1000));
      });
      exitTimer = window.setTimeout(tick, 1000);
    }
    tick();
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
          var liquidity = document.createElement("span");
          liquidity.className = "liquidity";
          var spread = row.spread_bps == null ? "—" : row.spread_bps + " bps";
          liquidity.textContent = "OI " + formatCompactMicro(row.oi_micro_usdt) +
            " · 24h " + formatCompactMicro(row.turnover_24h_micro_usdt) +
            " · " + spread;
          liquidity.title = "Open interest, 24h turnover and widest leg spread " +
            "in bps of underlying notional (Liquidity Gate L-3/L-5/L-6)";
          td.appendChild(liquidity);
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

  function renderTrades(trades) {
    text("trade-count", trades.length);
    var body = byId("trades-body");
    if (!body) { return; }
    body.textContent = "";
    trades.forEach(function (row) {
      var tr = document.createElement("tr");
      var rText = row.r_i == null ? "—" : (Number(row.r_i) >= 0 ? "+" : "") + row.r_i;
      var cells = [
        row.trade_id, row.strategy_id, row.regime_id, row.outcome, rText,
        formatMicro(row.r_plan_micro_usdt), formatMicro(row.net_pnl_micro_usdt),
        formatMicro(row.fees_micro_usdt), formatMicro(row.funding_micro_usdt),
        formatWhen(row.closed_at)
      ];
      cells.forEach(function (value, index) {
        var td = document.createElement("td");
        td.textContent = value == null ? "—" : String(value);
        if (index === 3) {
          td.className = "outcome " + String(row.outcome || "").toLowerCase();
        }
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  function renderRisk(payload) {
    var summary = (payload && payload.summary) || {};
    text("risk-approve", summary.APPROVE == null ? 0 : summary.APPROVE);
    text("risk-veto", summary.VETO == null ? 0 : summary.VETO);
    var events = (payload && payload.events) || [];
    var logs = (payload && payload.logs) || [];
    text("risk-event-count", events.length);
    text("log-count", logs.length);
    fillTable("risk-events-body", events.map(function (row) {
      return [row.gate_id, row.verdict, row.reason, row.candidate_id,
        row.cost_model_version, formatWhen(row.created_at)];
    }));
    fillTable("logs-body", logs.map(function (row) {
      return [row.level, row.subsystem, row.message, formatWhen(row.created_at)];
    }));
  }

  function renderLedger(payload) {
    var entries = (payload && payload.entries) || [];
    var funding = (payload && payload.funding) || [];
    text("ledger-count", entries.length);
    fillTable("ledger-body", entries.map(function (row) {
      return [row.entry_type, row.currency, ledgerAmount(row),
        formatMicro(row.balance_after_micro_usdt), row.description,
        formatWhen(row.created_at)];
    }));
    fillTable("funding-body", funding.map(function (row) {
      return [row.instrument_symbol, formatRateE8(row.funding_rate_e8),
        formatMicro(row.mark_price_micro_usdt) + " / " +
          formatMicro(row.index_price_micro_usdt),
        formatWhen(row.funding_at)];
    }));
  }

  function renderFinance(payload) {
    var reference = (payload && payload.reference) || {};
    text("fx-source", (reference.source || "—").replace("_", " "));
    var reserve = (payload && payload.tax_reserve) || [];
    var conversions = (payload && payload.fx_conversions) || [];
    fillTable("fx-body", [
      ["Pair", reference.pair || "USDT/INR"],
      ["Rate", reference.rate_text || "—"],
      ["Source", reference.source || "—"],
      ["Updated", formatWhen(reference.updated_at)],
      ["TDS reserve", reserve.length + " entries"],
      ["FX conversions", conversions.length + " entries"]
    ]);

    var points = (payload && payload.equity) || [];
    var svg = byId("equity-spark");
    if (!svg) { return; }
    while (svg.firstChild) { svg.removeChild(svg.firstChild); }
    if (!points.length) {
      text("equity-latest", "—");
      text("equity-meta", "No daily snapshots yet.");
      return;
    }
    var values = points.map(function (row) { return Number(row.equity_micro_usdt); });
    var latest = values[values.length - 1];
    text("equity-latest", formatMicro(latest) + " USDT");
    var newest = points[points.length - 1];
    text("equity-meta", points.length + " daily snapshot(s) · " +
      points[0].snapshot_date + " → " + newest.snapshot_date +
      " · cash " + formatMicro(newest.cash_micro_usdt) +
      " · unrealized " + formatMicro(newest.unrealized_pnl_micro_usdt));

    var min = Math.min.apply(null, values);
    var max = Math.max.apply(null, values);
    var span = max - min;
    var coords = [];
    values.forEach(function (value, index) {
      var x = values.length === 1 ? 160 : (index / (values.length - 1)) * 320;
      var y = span === 0 ? 40 : 70 - ((value - min) / span) * 55;
      coords.push(x.toFixed(2) + "," + y.toFixed(2));
    });
    var line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    line.setAttribute("points", coords.join(" "));
    line.setAttribute("class", "spark-line");
    svg.appendChild(line);
    if (values.length === 1) {
      var dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      dot.setAttribute("cx", "160");
      dot.setAttribute("cy", coords[0].split(",")[1]);
      dot.setAttribute("r", "2.5");
      dot.setAttribute("class", "spark-dot");
      svg.appendChild(dot);
    }
  }

  function applyDashboard(payload) {
    lastDashboard = payload;
    renderSnapshot(payload.snapshot || {});
    renderBuckets(payload.buckets || []);
    renderPositions(payload.positions || []);
    renderChain(payload.chain || {});
    renderTrades(payload.trades || []);
    renderRisk(payload.risk || {});
    renderLedger(payload.ledger || {});
    renderFinance(payload.finance || {});
    renderWallet(payload.wallet || {});
    renderTelemetry(payload.telemetry);
    renderFeedScopes(payload.telemetry);
    if (payload.intelligence) {
      renderCapabilities(payload.intelligence.capabilities || []);
      if (!payload.telemetry) {
        renderFunnel(payload.intelligence.funnel);
      }
    }
    if (payload.telemetry) {
      drainEvents(payload.telemetry.events);
    }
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
