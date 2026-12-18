(() => {
  const $ = (id) => document.getElementById(id);

  let monitorWs = null;
  let simWs = null;
  let simCallSid = null;
  let calls = [];
  let selectedCallSid = null;
  let catalog = [];

  const wsProto = location.protocol === "https:" ? "wss:" : "ws:";

  function logWire(dir, obj) {
    const el = $("wireLog");
    const ts = new Date().toLocaleTimeString();
    const line = "[" + ts + "] " + dir + " " + JSON.stringify(obj) + "\n";
    if (el.textContent.startsWith("Click ")) el.textContent = "";
    el.textContent += line;
    el.scrollTop = el.scrollHeight;
  }

  async function loadHealth() {
    try {
      const r = await fetch("/api/health");
      const h = await r.json();
      const el = $("healthBadges");
      el.innerHTML = [
        '<span class="badge badge-ok">Server Online</span>',
        h.gemini_configured
          ? '<span class="badge badge-ok">Gemini Live (' + h.gemini_model + ')</span>'
          : '<span class="badge badge-warn">Local Fallback Engine</span>',
        h.twilio_configured
          ? '<span class="badge badge-ok">Twilio SMS/Voice Ready</span>'
          : '<span class="badge badge-info">Twilio Webhook Ready</span>',
        '<span class="badge">' + h.catalog_count + ' Verified Hackathons</span>'
      ].join("");
    } catch {
      $("healthBadges").innerHTML = '<span class="badge badge-bad">Offline</span>';
    }
  }

  async function loadCatalog() {
    const r = await fetch("/api/hackathons");
    const data = await r.json();
    catalog = data.hackathons || [];
    renderCatalog();
  }

  function renderCatalog() {
    const zeroOnly = $("fltZero").checked;
    const soloOnly = $("fltSolo").checked;
    const ilOnly = $("fltIsrael").checked;

    const filtered = catalog.filter((h) => {
      if (zeroOnly && (!h.zero_cost_possible || h.requires_credit_card)) return false;
      if (soloOnly && !h.solo_allowed) return false;
      if (ilOnly) {
        const excl = (h.excluded_countries || []).map((c) => c.toLowerCase());
        const allow = (h.allowed_countries || []).map((c) => c.toLowerCase());
        if (excl.includes("israel")) return false;
        if (allow.length && !allow.includes("israel")) return false;
      }
      return true;
    });

    $("catalogGrid").innerHTML = filtered.map((h) => {
      const excl = (h.excluded_countries || []).map((c) => c.toLowerCase());
      const allow = (h.allowed_countries || []).map((c) => c.toLowerCase());
      const ilOk = !excl.includes("israel") && (!allow.length || allow.includes("israel"));
      const zeroOk = h.zero_cost_possible && !h.requires_credit_card;
      return '<div class="hack-card">' +
        '<div class="hack-top">' +
          '<div class="hack-title">' + escapeHtml(h.name) + '</div>' +
          '<div class="hack-prize">$' + Number(h.prize_pool_usd || 0).toLocaleString() + '</div>' +
        '</div>' +
        '<div class="hack-badges">' +
          '<span class="badge ' + (zeroOk ? "badge-ok" : "badge-bad") + '">' + (zeroOk ? "$0 / No Card" : "Paid / Card") + '</span>' +
          '<span class="badge ' + (ilOk ? "badge-ok" : "badge-bad") + '">' + (ilOk ? "Israel OK" : "Israel Excluded") + '</span>' +
          '<span class="badge ' + (h.solo_allowed ? "badge-info" : "badge-warn") + '">' + (h.solo_allowed ? "Solo OK" : "Team Only") + '</span>' +
          (h.students_only ? '<span class="badge badge-warn">Students Only</span>' : "") +
          '<span class="badge">' + escapeHtml(h.platform) + '</span>' +
        '</div>' +
        '<div class="hack-note">' + escapeHtml(h.cost_notes || "") + '</div>' +
      '</div>';
    }).join("");
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function connectMonitor() {
    monitorWs = new WebSocket(wsProto + "//" + location.host + "/ws/monitor");
    monitorWs.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "snapshot") {
        calls = msg.calls || [];
        if (calls.length && !selectedCallSid) selectedCallSid = calls[0].call_sid;
      } else if (msg.type === "call_started") {
        calls = [msg.call, ...calls.filter((c) => c.call_sid !== msg.call.call_sid)];
        selectedCallSid = msg.call.call_sid;
      } else if (msg.type === "transcript") {
        const c = calls.find((x) => x.call_sid === msg.call_sid);
        if (c) {
          c.transcript.push(msg.entry);
          if (msg.entry.ttft_ms != null) c.last_ttft_ms = msg.entry.ttft_ms;
        }
      } else if (msg.type === "tool_call") {
        const c = calls.find((x) => x.call_sid === msg.call_sid);
        if (c) c.tool_calls.push(msg.entry);
      } else if (msg.type === "interrupt") {
        const c = calls.find((x) => x.call_sid === msg.call_sid);
        if (c) c.interrupts = (c.interrupts || 0) + 1;
      } else if (msg.type === "dtmf") {
        const c = calls.find((x) => x.call_sid === msg.call_sid);
        if (c) c.dtmf_events.push(msg.event);
      } else if (msg.type === "call_ended") {
        const c = calls.find((x) => x.call_sid === msg.call_sid);
        if (c) c.status = "ended";
      }
      renderMonitor();
    };
    monitorWs.onclose = () => setTimeout(connectMonitor, 2000);
  }

  function renderMonitor() {
    $("mCalls").textContent = String(calls.length);
    const active = calls.find((c) => c.call_sid === selectedCallSid) || calls[0];

    $("callTabs").innerHTML = calls.map((c) => {
      const cls = active && c.call_sid === active.call_sid ? "call-tab active" : "call-tab";
      const dot = c.status === "active" ? "● " : "○ ";
      return '<button class="' + cls + '" data-sid="' + escapeHtml(c.call_sid) + '">' +
        dot + escapeHtml(c.call_sid.slice(0, 14)) + ' (' + escapeHtml(c.mode) + ')</button>';
    }).join("");

    document.querySelectorAll(".call-tab").forEach((b) => {
      b.onclick = () => { selectedCallSid = b.dataset.sid; renderMonitor(); };
    });

    if (!active) return;

    $("mTtft").textContent = active.last_ttft_ms != null ? active.last_ttft_ms + " ms" : "—";
    $("mTools").textContent = String((active.tool_calls || []).length);
    $("mInterrupts").textContent = String(active.interrupts || 0);

    const tList = $("transcriptList");
    if (!active.transcript.length) {
      tList.innerHTML = '<div class="empty">Call connected. Waiting for caller speech or DTMF&hellip;</div>';
    } else {
      tList.innerHTML = active.transcript.map((m) => {
        const cls = m.role === "caller" ? "msg msg-caller" : m.role === "assistant" ? "msg msg-assistant" : "msg msg-system";
        const metaRight = m.ttft_ms != null ? m.ttft_ms + " ms" : "";
        return '<div class="' + cls + '">' +
          '<div class="msg-meta"><span>' + escapeHtml(m.role.toUpperCase()) + '</span><span>' + metaRight + '</span></div>' +
          '<div>' + escapeHtml(m.text) + '</div>' +
        '</div>';
      }).join("");
      tList.scrollTop = tList.scrollHeight;
    }

    const toolEl = $("toolList");
    if (!active.tool_calls.length) {
      toolEl.innerHTML = '<div class="empty">No tools called yet in this session.</div>';
    } else {
      toolEl.innerHTML = active.tool_calls.map((t) => {
        return '<div class="tool-card">' +
          '<div class="tool-head"><span class="tool-name">' + escapeHtml(t.name) + '()</span><span class="tool-dur">' + t.duration_ms + ' ms</span></div>' +
          '<pre class="tool-json">args: ' + escapeHtml(JSON.stringify(t.args)) + '\nresult: ' + escapeHtml(JSON.stringify(t.result, null, 2)) + '</pre>' +
        '</div>';
      }).join("");
      toolEl.scrollTop = toolEl.scrollHeight;
    }
  }

  function setSimConnected(connected) {
    $("btnConnect").disabled = connected;
    $("btnHangup").disabled = !connected;
    $("promptInput").disabled = !connected;
    $("btnSend").disabled = !connected;
    $("btnInterrupt").disabled = !connected;
    document.querySelectorAll(".dtmf-btn").forEach((b) => (b.disabled = !connected));
    $("simState").textContent = connected ? "Connected (" + simCallSid + ")" : "Idle";
  }

  function startSimCall() {
    simCallSid = "CA_SIM_" + Math.random().toString(16).slice(2, 10);
    simWs = new WebSocket(wsProto + "//" + location.host + "/ws");
    simWs.onopen = () => {
      setSimConnected(true);
      const setupMsg = {
        type: "setup",
        sessionId: "VX_SIM_" + Date.now(),
        callSid: simCallSid,
        from: $("simCaller").value.trim() || "+972501234567",
        to: "+18005550199",
        direction: "inbound",
        callType: "PSTN"
      };
      simWs.send(JSON.stringify(setupMsg));
      logWire("->", setupMsg);
    };
    simWs.onmessage = (ev) => {
      const data = JSON.parse(ev.data);
      logWire("<-", data);
      if (data.type === "end") {
        simWs.close();
      }
    };
    simWs.onclose = () => {
      setSimConnected(false);
      simWs = null;
    };
  }

  function sendPrompt(text) {
    if (!simWs || simWs.readyState !== WebSocket.OPEN) {
      startSimCall();
      setTimeout(() => sendPrompt(text), 250);
      return;
    }
    const msg = { type: "prompt", voicePrompt: text, lang: "en-US", last: true };
    simWs.send(JSON.stringify(msg));
    logWire("->", msg);
  }

  $("btnConnect").onclick = startSimCall;
  $("btnHangup").onclick = () => { if (simWs) simWs.close(); };
  $("btnClearWire").onclick = () => { $("wireLog").textContent = ""; };
  $("btnInterrupt").onclick = () => {
    if (!simWs || simWs.readyState !== WebSocket.OPEN) return;
    const msg = { type: "interrupt", utteranceUntilInterrupt: "Caller barged in", durationUntilInterruptMs: 320 };
    simWs.send(JSON.stringify(msg));
    logWire("->", msg);
  };

  $("promptForm").onsubmit = (e) => {
    e.preventDefault();
    const val = $("promptInput").value.trim();
    if (!val) return;
    $("promptInput").value = "";
    sendPrompt(val);
  };

  document.querySelectorAll(".chip").forEach((btn) => {
    btn.onclick = () => sendPrompt(btn.dataset.prompt);
  });

  document.querySelectorAll(".dtmf-btn").forEach((btn) => {
    btn.onclick = () => {
      if (!simWs || simWs.readyState !== WebSocket.OPEN) return;
      const msg = { type: "dtmf", digit: btn.dataset.digit };
      simWs.send(JSON.stringify(msg));
      logWire("->", msg);
    };
  });

  ["fltZero", "fltSolo", "fltIsrael"].forEach((id) => {
    $(id).onchange = renderCatalog;
  });

  loadHealth();
  loadCatalog();
  connectMonitor();
})();
