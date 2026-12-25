// Review in a browser (0.8.62): the first-party client. No build step, no dependency.
// Library text is only ever set with textContent; nothing is parsed as HTML.
(function () {
  "use strict";

  var PROOF_KEY = "mp3c.review.proof";
  var launchCode = null;
  // The one-time launch code travels in the fragment only; it is removed before any request.
  if (location.hash.indexOf("#launch=") === 0) {
    launchCode = decodeURIComponent(location.hash.slice(8));
  }
  if (location.hash) {
    history.replaceState(null, "", location.pathname);
  }

  var STATE_TITLES = {
    decide: "To decide", approved: "Approved", applied: "Applied", kept: "Kept",
    skipped: "Skipped", all: "All"
  };
  var KEEP_FIELDS = new Set([
    "title", "artist", "album", "album_artist", "date", "genre",
    "composer", "producer", "publisher", "track", "disc"
  ]);

  function appendComparisonValue(parent, value, runs) {
    if (!runs || !runs.length) {
      parent.append(value || "—");
      return;
    }
    runs.forEach(function (run) {
      if (run[1]) {
        parent.appendChild(el("strong", { class: "comparison-change" }, run[0]));
      } else {
        parent.append(run[0]);
      }
    });
  }

  var app = {
    proof: null,
    session: null,
    query: { state: "decide", facets: [], q: "", sort: "queue", desc: false },
    rows: [],
    cursor: null,
    selected: null,
    detail: null,
    checked: new Set(),
    revision: null,
    feed: null,
    feedDelay: 1000,
    queueAbort: null,
    countsAbort: null,
    lastDecisionKey: null,
    deciding: false,
    writable: true,
    applyOpening: false,
    apply: null,
    jobsTimer: null
  };

  function $(id) { return document.getElementById(id); }
  function el(tag, attrs, text) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        if (key === "class") { node.className = attrs[key]; }
        else if (key.indexOf("data-") === 0 || key.indexOf("aria-") === 0 || key === "role" ||
                 key === "type" || key === "id" || key === "value" || key === "tabindex") {
          node.setAttribute(key, String(attrs[key]));
        } else { node[key] = attrs[key]; }
      });
    }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }
  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }
  function announce(text) {
    var live = $("live");
    live.textContent = "";
    window.setTimeout(function () { live.textContent = text; }, 30);
  }
  function plainCount(value) {
    return typeof value === "number" ? value.toLocaleString() : "";
  }

  function ApiError(status, body) {
    this.status = status;
    this.code = (body && body.error) || "failed";
    this.message = (body && body.message) || "Review could not answer. Refresh the page.";
    this.action = body && body.action;
  }

  function api(path, options) {
    options = options || {};
    var headers = { "Accept": "application/json" };
    if (app.proof) { headers["X-Review-Proof"] = app.proof; }
    if (options.background) { headers["X-Review-Background"] = "1"; }
    var init = {
      method: options.method || "GET", headers: headers, credentials: "same-origin",
      cache: "no-store", redirect: "error", referrerPolicy: "no-referrer"
    };
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.body);
    }
    if (options.signal) { init.signal = options.signal; }
    return fetch(path, init).then(function (response) {
      if (options.raw) {
        if (!response.ok) { throw new ApiError(response.status, null); }
        return response;
      }
      return response.json().catch(function () { return {}; }).then(function (body) {
        if (!response.ok) {
          var error = new ApiError(response.status, body);
          if (response.status === 401) { signedOut(error.message); }
          throw error;
        }
        return body;
      });
    });
  }

  // -- sign-in ------------------------------------------------------------------------------

  function showSignIn(message, offerButton) {
    $("review").hidden = true;
    $("sign-out").hidden = true;
    $("signin").hidden = false;
    $("signin-message").textContent = message;
    $("signin-button").hidden = !offerButton;
    if (offerButton) { $("signin-button").focus(); }
  }

  function signedOut(message) {
    app.proof = null;
    app.session = null;
    closeApply();
    try { sessionStorage.removeItem(PROOF_KEY); } catch (ignored) { /* private mode */ }
    stopFeed();
    showSignIn(message, false);
  }

  function exchange() {
    var meta = document.querySelector('meta[name="mp3c-bootstrap"]');
    var nonce = meta ? meta.getAttribute("content") : "";
    $("signin-button").disabled = true;
    api("/review/session/exchange", { method: "POST", body: { code: launchCode, nonce: nonce } })
      .then(function (result) {
        launchCode = null;
        app.proof = result.proof;
        try { sessionStorage.setItem(PROOF_KEY, result.proof); } catch (ignored) { /* none */ }
        return api("/review/api/session").catch(function (error) {
          if (error.status === 401) {
            showSignIn("This browser did not keep Review's sign-in cookie for this address. " +
              "Use another browser, or allow cookies for this page, then open Review again " +
              "from BeatNeat.", false);
          }
          throw error;
        });
      })
      .then(started)
      .catch(function (error) {
        $("signin-button").disabled = false;
        if (error && error.status !== 401) { showSignIn(error.message || "Sign-in failed.", false); }
      });
  }

  function boot() {
    $("signin-button").addEventListener("click", exchange);
    var mode = document.documentElement.getAttribute("data-mode");
    if (mode === "off") {
      showSignIn("Review in a browser is off. Turn it on in BeatNeat's Settings.", false);
      return;
    }
    if (launchCode) {
      showSignIn("Select Open Review to sign in to Review on this computer.", true);
      return;
    }
    try { app.proof = sessionStorage.getItem(PROOF_KEY); } catch (ignored) { app.proof = null; }
    if (!app.proof) {
      showSignIn("Open Review from BeatNeat to sign in.", false);
      return;
    }
    api("/review/api/session").then(started).catch(function () { /* signedOut shows why */ });
  }

  function started(session) {
    app.session = session;
    $("signin").hidden = true;
    $("review").hidden = false;
    $("sign-out").hidden = false;
    var can = canDecide();
    document.querySelectorAll("[data-bulk='approve'],[data-bulk='keep'],[data-action='approve']," +
      "[data-action='keep'],[data-action='undo']").forEach(function (button) {
      button.hidden = !can;
    });
    $("desktop-note").textContent = can
      ? (session.apply === "browser" ? "Lyrics and cover tools run from the desktop." :
        "Apply, value editing and album decisions are in BeatNeat's desktop.")
      : "View only. Decisions are off in BeatNeat's Settings.";
    showWriter(session.writer);
    var hours = Math.max(1, Math.round(session.ends_in_seconds / 3600));
    $("session-status").textContent = "Signed in · ends in about " + hours + " h";
    buildRail();
    reload(true);
    loadJobs();
    startFeed();
    $("queue-region").focus();
  }

  function canDecide() {
    return !!(app.session && app.session.permissions.indexOf("decide") >= 0);
  }
  function canControlJobs() {
    return !!(app.session && app.session.permissions.indexOf("jobs") >= 0);
  }

  function showWriter(writer) {
    var status = $("writer-status");
    var writable = !writer || writer.writes_accepted !== false;
    if (writable !== app.writable) {
      app.writable = writable;
      updateBulk();
      if (app.detail) { renderDetail(app.detail); }
      updateApplyConfirmation();
    }
    if (writer && !writer.writes_accepted && writer.message) {
      status.hidden = false;
      status.textContent = writer.message;
    } else {
      status.hidden = true;
      status.textContent = "";
    }
  }

  // -- the queue ----------------------------------------------------------------------------

  function queryString(extra) {
    var params = new URLSearchParams();
    params.set("state", app.query.state);
    if (app.query.facets.length) { params.set("facets", app.query.facets.join(",")); }
    if (app.query.q) { params.set("q", app.query.q); }
    if (app.query.sort !== "queue") { params.set("sort", app.query.sort); }
    if (app.query.desc) { params.set("desc", "1"); }
    Object.keys(extra || {}).forEach(function (key) { params.set(key, extra[key]); });
    return params.toString();
  }

  function reload(first) {
    if (app.queueAbort) { app.queueAbort.abort(); }
    var controller = new AbortController();
    app.queueAbort = controller;
    $("queue-title").textContent = STATE_TITLES[app.query.state];
    $("queue-summary").textContent = "Loading…";
    var keep = app.selected;
    api("/review/api/queue?" + queryString(), { signal: controller.signal })
      .then(function (page) {
        if (controller !== app.queueAbort) { return; }
        app.rows = page.rows;
        app.cursor = page.cursor;
        app.revision = page.revision;
        $("updated-banner").hidden = true;
        renderRows(false);
        summary(page);
        if (keep && !app.rows.some(function (row) { return row.ref === keep; })) {
          if (!first) { announce("The selected proposal left this list."); }
          select(null);
        }
      })
      .catch(function (error) {
        if (error && error.name === "AbortError") { return; }
        if (error && error.code === "superseded") { return; }
        $("queue-summary").textContent = error.message || "The queue could not be read.";
      });
    loadCounts();
  }

  function summary(page) {
    var text;
    if (page.loading) {
      text = "Building the filters for the whole queue. This takes a moment the first time.";
      window.setTimeout(function () { if (app.query.facets.length || app.query.q) { reload(); } }, 3000);
    } else if (!app.rows.length) {
      text = "";
    } else {
      text = app.rows.length.toLocaleString() + " shown" + (page.cursor ? " · more below" : "");
    }
    $("queue-summary").textContent = text;
    var empty = $("queue-empty");
    empty.hidden = !!app.rows.length || page.loading;
    empty.textContent = app.query.facets.length || app.query.q
      ? "No proposal matches these filters." : "Nothing here.";
    $("load-more").hidden = !page.cursor;
  }

  function loadMore() {
    if (!app.cursor) { return; }
    var button = $("load-more");
    button.disabled = true;
    api("/review/api/queue?" + queryString({ cursor: app.cursor }))
      .then(function (page) {
        app.rows = app.rows.concat(page.rows);
        app.cursor = page.cursor;
        renderRows(true, page.rows.length);
        summary(page);
        if (page.revision_changed) { loadCounts(); }
      })
      .catch(function (error) { announce(error.message); })
      .then(function () { button.disabled = false; });
  }

  function renderRows(appended, added) {
    var body = $("queue-rows");
    var start = 0;
    if (!appended) { clear(body); } else { start = app.rows.length - added; }
    for (var index = start; index < app.rows.length; index += 1) {
      body.appendChild(rowElement(app.rows[index]));
    }
    updateBulk();
  }

  function rowElement(row) {
    var tr = el("tr", { "data-ref": row.ref, "aria-selected": row.ref === app.selected ? "true" : "false" });
    tr.tabIndex = row.ref === app.selected ? 0 : -1;
    if (row.needs_you) { tr.className = "needs-you"; }
    var checkCell = el("td", { class: "col-check" });
    var box = el("input", { type: "checkbox" });
    box.checked = app.checked.has(row.ref);
    box.setAttribute("aria-label", "Select " + (row.title || row.file));
    box.addEventListener("click", function (event) {
      event.stopPropagation();
      if (box.checked) { app.checked.add(row.ref); } else { app.checked.delete(row.ref); }
      updateBulk();
    });
    checkCell.appendChild(box);
    tr.appendChild(checkCell);
    var file = el("td", { class: "mono" }, row.file);
    file.title = row.file;
    tr.appendChild(file);
    tr.appendChild(el("td", null, row.artist));
    tr.appendChild(el("td", null, row.title));
    tr.appendChild(el("td", null, row.album));
    tr.appendChild(el("td", { class: "num" }, row.confidence === null || row.confidence === undefined ? "—" : row.confidence + " %"));
    // 0.8.64: the desktop's Integrity badge; a check by an older version is neutral, not red.
    var integrityCell = el("td");
    if (row.integrity) {
      var mark = el("span", { class: row.damaged ? "state-badge failure" : "state-badge" }, row.integrity);
      integrityCell.title = row.integrity;
      integrityCell.appendChild(mark);
    }
    tr.appendChild(integrityCell);
    var stateCell = el("td");
    var badge = el("span", { class: "state-badge " + (row.approved ? "approved" : row.tone) },
      row.skipped ? "Skipped" : row.state);
    stateCell.appendChild(badge);
    tr.appendChild(stateCell);
    tr.appendChild(el("td", null, row.changes));
    tr.addEventListener("click", function () { select(row.ref, true); });
    tr.addEventListener("keydown", function (event) {
      if (event.key === "Enter") { select(row.ref, true); openInspector(); }
      if (event.key === "ArrowDown") { event.preventDefault(); move(1); }
      if (event.key === "ArrowUp") { event.preventDefault(); move(-1); }
    });
    return tr;
  }

  function rowIndex(ref) {
    for (var index = 0; index < app.rows.length; index += 1) {
      if (app.rows[index].ref === ref) { return index; }
    }
    return -1;
  }

  function select(ref, focusRow) {
    app.selected = ref;
    updateApplyActions();
    document.querySelectorAll("#queue-rows tr").forEach(function (tr) {
      var chosen = tr.getAttribute("data-ref") === ref;
      tr.setAttribute("aria-selected", chosen ? "true" : "false");
      tr.tabIndex = chosen ? 0 : -1;
      if (chosen && focusRow) { tr.focus(); }
    });
    if (!ref) {
      app.detail = null;
      $("inspector-body").hidden = true;
      $("inspector-empty").hidden = false;
      return;
    }
    loadDetail(ref);
  }

  function move(step) {
    if (!app.rows.length) { return; }
    var index = rowIndex(app.selected);
    var next = index < 0 ? 0 : Math.min(app.rows.length - 1, Math.max(0, index + step));
    select(app.rows[next].ref, true);
    if (step > 0 && next === app.rows.length - 1 && app.cursor) { loadMore(); }
  }

  function nextUndecided(fromRef) {
    var index = rowIndex(fromRef);
    for (var at = index + 1; at < app.rows.length; at += 1) {
      if (app.rows[at].decidable && !app.rows[at].skipped) { return app.rows[at].ref; }
    }
    return null;
  }

  // -- the inspector ------------------------------------------------------------------------

  function openInspector() {
    document.querySelector(".review").classList.add("inspecting");
    $("inspector").focus();
  }

  function loadDetail(ref) {
    if (app.detail && app.detail.ref !== ref) { app.detail = null; }
    $("inspector-empty").hidden = true;
    $("inspector-body").hidden = true;
    api("/review/api/rows/" + encodeURIComponent(ref)).then(function (detail) {
      if (app.selected !== ref) { return; }
      // A mismatched page and server must never guess a field from its caption.
      var missing = new Set(KEEP_FIELDS);
      if (!Array.isArray(detail.fields) ||
          !detail.fields.every(function (field) { return field && missing.delete(field.name); }) ||
          missing.size || (detail.file_name && detail.file_name.name !== "filename")) {
        throw new Error("Refresh Review to see the current fields.");
      }
      app.detail = detail;
      renderDetail(detail);
      loadWhy(ref);
      loadCover(detail);
    }).catch(function (error) {
      if (app.selected !== ref) { return; }
      app.detail = null;
      $("inspector-body").hidden = true;
      $("inspector-empty").hidden = false;
      $("inspector-empty").textContent = error.message;
    });
  }

  function renderDetail(detail) {
    $("inspector-body").hidden = false;
    $("detail-file").textContent = detail.file;
    $("detail-state").textContent = detail.skipped ? "Skipped" : detail.state;
    $("detail-confidence").textContent = detail.confidence === null || detail.confidence === undefined
      ? "No confidence shown" : "Confidence " + detail.confidence + " %";
    $("detail-cover").textContent = detail.cover.status;
    var warnings = $("detail-warnings");
    clear(warnings);
    detail.warnings.forEach(function (text) { warnings.appendChild(el("li", null, text)); });
    var fields = $("detail-fields");
    clear(fields);
    var updateAlbumArtist = null;
    detail.fields.forEach(function (field) {
      var tr = el("tr", { class: field.changes ? "changes" : "" });
      tr.appendChild(el("th", { scope: "row" }, field.label));
      var now = el("td", { class: "comparison-text" });
      var proposed = el("td", { class: "comparison-text" });
      var dates = null;
      appendComparisonValue(now, field.now, field.now_runs);
      if (field.name === "date" && field.choices && field.choices.length && canDecide()) {
        dates = el("select", { "data-date-choice": "", "aria-label": "Proposed date" });
        field.choices.forEach(function (choice) {
          dates.appendChild(el("option", { value: choice }, choice));
        });
        dates.value = field.proposed;
        dates.addEventListener("change", function () {
          tr.classList.toggle("changes", dates.value !== field.now);
        });
        proposed.appendChild(dates);
      } else {
        appendComparisonValue(proposed, field.proposed, field.proposed_runs);
      }
      if (field.difference) {
        proposed.appendChild(el("small", { class: "comparison-kind" }, field.difference));
      }
      if (field.name === "album_artist" && detail.album_artist_keeps) {
        updateAlbumArtist = function () {
          var checked = function (name) {
            var control = fields.querySelector('input[data-keep="' + name + '"]');
            return (control && control.checked) ||
              (detail.album_artist_policy_keeps || []).indexOf(name) >= 0;
          };
          var album = checked("album");
          var artist = checked("artist");
          var key = checked("album_artist") ? "album_artist" :
            album && artist ? "both" : album ? "album" : artist ? "artist" : "";
          var current = detail.album_artist_keeps[key] || field;
          clear(now);
          clear(proposed);
          appendComparisonValue(now, current.now, current.now_runs);
          appendComparisonValue(proposed, current.proposed, current.proposed_runs);
          if (current.difference) {
            proposed.appendChild(el("small", { class: "comparison-kind" }, current.difference));
          }
          tr.classList.toggle("changes", current.changes);
        };
      }
      tr.appendChild(now);
      tr.appendChild(proposed);
      var keepCell = el("td");
      if (field.changes && canDecide()) {
        var box = el("input", { type: "checkbox", "data-keep": field.name });
        box.setAttribute("aria-label", "Keep the current " + field.label.toLowerCase());
        if (field.name === "date" && field.date_proposed) {
          box.dataset.dateProposed = field.date_proposed;
          box.checked = Boolean(field.keep_checked);
          if (dates) {
            dates.disabled = box.checked;
            box.addEventListener("change", function () { dates.disabled = box.checked; });
          }
        }
        keepCell.appendChild(box);
      }
      tr.appendChild(keepCell);
      fields.appendChild(tr);
    });
    fields.onchange = updateAlbumArtist;
    if (updateAlbumArtist) { updateAlbumArtist(); }
    var fileName = $("detail-filename");
    clear(fileName);
    if (detail.file_name) {
      fileName.append("File name: ");
      appendComparisonValue(fileName, detail.file_name.now, detail.file_name.now_runs);
      fileName.append(" → ");
      appendComparisonValue(fileName, detail.file_name.proposed, detail.file_name.proposed_runs);
      if (detail.file_name.difference) {
        fileName.appendChild(el("small", { class: "comparison-kind" }, detail.file_name.difference));
      }
      if (canDecide()) {
        var keepName = el("label");
        keepName.appendChild(el("input", { type: "checkbox", "data-keep": detail.file_name.name }));
        keepName.append(" Keep current file name");
        fileName.appendChild(keepName);
      }
    } else {
      fileName.textContent = "File name: unchanged";
    }
    // While another window writes (or recovery runs) decisions wait: the view may be stale.
    var decidable = detail.decidable && canDecide() && app.writable;
    var approved = detail.approved && canDecide() && app.writable;
    var reapprove = detail.needs_date_reapproval && approved;
    $("approve-action-label").textContent = detail.needs_date_reapproval ? "Approve again" : "Approve";
    setDisabled("[data-action='approve']", !(decidable || reapprove));
    setDisabled("[data-action='keep']", !decidable);
    setDisabled("[data-action='skip']", !detail.decidable);
    setDisabled("[data-action='undo']", !approved);
    $("decide-note").textContent = detail.damaged
      ? "A damaged source is decided on its own." : (detail.desktop_only || "");
  }

  function setDisabled(selector, disabled) {
    document.querySelectorAll(selector).forEach(function (button) { button.disabled = disabled; });
  }

  function loadWhy(ref) {
    ["why-verdict", "why-meters", "why-steps", "why-sources", "why-reasons"].forEach(function (id) {
      clear($(id));
    });
    api("/review/api/rows/" + encodeURIComponent(ref) + "/why").then(function (result) {
      if (app.selected !== ref) { return; }
      var why = result.why;
      var verdict = $("why-verdict");
      why.verdict.forEach(function (segment) {
        verdict.appendChild(segment.bold ? el("strong", null, segment.text) : document.createTextNode(segment.text));
      });
      why.meters.forEach(function (meter) {
        var box = el("div");
        box.appendChild(el("span", null, meter.label + (meter.percent !== null && meter.percent !== undefined ? " · " + meter.percent + " %" : "")));
        var bar = el("div", { class: "meter-bar", role: "img", "aria-label": meter.label + " " + (meter.percent || 0) + " %" });
        var fill = el("span");
        fill.style.width = Math.max(0, Math.min(100, Number(meter.percent) || 0)) + "%";
        bar.appendChild(fill);
        box.appendChild(bar);
        if (meter.text) { box.appendChild(el("p", { class: "muted" }, meter.text)); }
        $("why-meters").appendChild(box);
      });
      why.steps.forEach(function (step) {
        var li = el("li", { class: step.overruled ? "overruled" : "" });
        li.appendChild(el("strong", null, step.field + ": "));
        li.appendChild(document.createTextNode(step.value + (step.decided_by ? " · " + step.decided_by : "")));
        step.checks.forEach(function (check) { li.appendChild(el("div", { class: "muted" }, check)); });
        $("why-steps").appendChild(li);
      });
      why.sources.forEach(function (source) {
        $("why-sources").appendChild(el("li", null, source.name + (source.verdict ? " · " + source.verdict : "") + (source.text ? " · " + source.text : "")));
      });
      why.reasons.concat(why.notes).forEach(function (reason) {
        $("why-reasons").appendChild(el("li", null, reason));
      });
    }).catch(function () { /* Why stays empty; the proposal itself is shown */ });
  }

  function loadCover(detail) {
    var image = $("cover");
    if (image.dataset.url) { URL.revokeObjectURL(image.dataset.url); delete image.dataset.url; }
    image.hidden = true;
    if (!detail.cover.thumbnail || !(app.session && app.session.thumbnails)) { return; }
    var ref = detail.ref;
    api("/review/api/rows/" + encodeURIComponent(ref) + "/cover", { raw: true, background: true })
      .then(function (response) { return response.blob(); })
      .then(function (blob) {
        if (app.selected !== ref || blob.type !== "image/jpeg") { return; }
        var url = URL.createObjectURL(blob);
        image.dataset.url = url;
        image.src = url;
        image.alt = "Cover of " + (detail.title || detail.file);
        image.hidden = false;
      })
      .catch(function () { /* the cover status text stays */ });
  }

  // -- decisions ----------------------------------------------------------------------------

  function keptFields() {
    var keep = [];
    document.querySelectorAll("#detail-fields input[data-keep], #detail-filename input[data-keep]").forEach(function (box) {
      if (box.checked) { keep.push(box.getAttribute("data-keep")); }
    });
    return keep;
  }

  function decide(action) {
    if (!app.detail || app.deciding) { return; }
    var detail = app.detail;
    if (action !== "skip" && action !== "unskip" && !canDecide()) { return; }
    app.deciding = true;
    var body = { ref: detail.ref, action: action, precondition: detail.precondition };
    if (action === "approve") {
      body.keep = keptFields();
      var dates = document.querySelector("#detail-fields select[data-date-choice]");
      var keepDate = document.querySelector("#detail-fields input[data-date-proposed]");
      if (keepDate && !keepDate.checked) {
        body.date_choice = dates ? dates.value : keepDate.dataset.dateProposed;
      }
    }
    var next = nextUndecided(detail.ref);
    api("/review/api/decide", { method: "POST", body: body }).then(function (result) {
      var words = { approved: "Approved", kept: "Kept as is", withdrawn: "Decision undone",
        skipped: "Skipped", unskipped: "Back in To decide",
        approved_as_is: "Approved as is · up to date; nothing was written" };
      announce(words[result.result] + ": " + (detail.title || detail.file));
      var index = rowIndex(detail.ref);
      if (index >= 0) {
        if (result.row) { app.rows[index] = result.row; }
        if (action === "skip") { app.rows[index].skipped = true; }
        replaceRow(app.rows[index]);
      }
      loadCounts();
      if (action === "approve" || action === "keep" || action === "skip") {
        select(next, true);
      } else {
        loadDetail(detail.ref);
      }
    }).catch(function (error) {
      announce(error.message);
      $("decide-note").textContent = error.message;
      if (error.code === "review_changed" || error.code === "stale") { loadDetail(detail.ref); }
    }).then(function () { app.deciding = false; });
  }

  function replaceRow(row) {
    var old = document.querySelector('#queue-rows tr[data-ref="' + CSS.escape(row.ref) + '"]');
    if (old) { old.parentNode.replaceChild(rowElement(row), old); }
  }

  // -- bulk -----------------------------------------------------------------------------------

  function updateBulk() {
    var count = app.checked.size;
    $("bulk-bar").hidden = count === 0;
    $("bulk-count").textContent = count.toLocaleString() + " selected";
    document.querySelectorAll("[data-bulk]").forEach(function (button) {
      var action = button.getAttribute("data-bulk");
      button.disabled = count === 0 || count > 50 ||
        (action !== "skip" && (!canDecide() || !app.writable));
    });
    var pageBox = $("check-page");
    pageBox.checked = count > 0 && app.rows.every(function (row) { return app.checked.has(row.ref); });
    updateApplyActions();
  }

  function confirmDialog(title, text, rows, excluded, okText) {
    return new Promise(function (resolve) {
      var dialog = $("confirm");
      $("confirm-title").textContent = title;
      $("confirm-text").textContent = text;
      var list = $("confirm-list");
      clear(list);
      (rows || []).forEach(function (row) { list.appendChild(el("li", null, row)); });
      $("confirm-excluded").textContent = excluded || "";
      $("confirm-ok").textContent = okText || "Confirm";
      dialog.addEventListener("close", function handler() {
        dialog.removeEventListener("close", handler);
        resolve(dialog.returnValue === "ok");
      });
      dialog.showModal();
      $("confirm-cancel").focus();
    });
  }

  function bulk(action) {
    var refs = Array.from(app.checked);
    if (!refs.length) { return; }
    var labels = { approve: "Approve selected", keep: "Keep selected as is", skip: "Skip selected" };
    api("/review/api/bulk/preview", { method: "POST", body: { action: action, refs: refs } })
      .then(function (preview) {
        var names = preview.rows.map(function (row) { return row.file || row.ref; });
        var excluded = preview.excluded.length
          ? preview.excluded.length + " left out: " + preview.excluded.map(function (row) {
            return row.file + " (" + row.why + ")";
          }).join("; ")
          : "";
        var label = preview.as_is ? "Approve selected as they are" : labels[action];
        var lead = preview.as_is
          ? preview.count.toLocaleString() + " tracks need no change; nothing is written and " +
            "they leave Review as Up to date:"
          : preview.count.toLocaleString() + " proposals.";
        if (preview.date_summary) { lead += " " + preview.date_summary; }
        return confirmDialog(label, lead, names, excluded, label).then(function (ok) {
          if (!ok) { return null; }
          return api("/review/api/bulk/commit", { method: "POST", body: { token: preview.token } });
        });
      })
      .then(function (result) {
        if (!result) { return; }
        var left = (result.left_out || []).map(function (row) {
          return row.file + " (" + row.why + ")";
        });
        announce(labels[action] + ": " + result.count.toLocaleString() + " done." +
          (left.length ? " Left out: " + left.join("; ") : ""));
        app.checked.clear();
        reload();
      })
      .catch(function (error) { announce(error.message); });
  }

  // -- exact file Apply ---------------------------------------------------------------------

  function canApply() {
    return !!(app.session && app.session.apply === "browser" && app.query.state === "approved");
  }

  function applySelection(single) {
    return single ? [app.selected].filter(Boolean) : Array.from(app.checked);
  }

  function applyPost(action, body, background) {
    return api("/review/api/apply/" + action, { method: "POST", body: body, background: background });
  }

  function updateApplyActions() {
    var offered = canApply();
    var bulk = $("apply-selected");
    bulk.hidden = !offered;
    bulk.disabled = !app.writable || app.applyOpening || app.checked.size > 256;
    var single = $("apply-current");
    var row = app.rows.find(function (entry) { return entry.ref === app.selected; });
    single.hidden = !offered || !row || !row.approved;
    single.disabled = !app.writable || app.applyOpening;
    if (app.apply && (!offered ||
        JSON.stringify(applySelection(app.apply.single)) !== app.apply.selection)) {
      closeApply();
    }
  }

  function closeApply() {
    var dialog = $("apply-dialog");
    if (dialog.open) { dialog.close(); }
  }

  function forgetApply() {
    var previous = app.apply;
    app.apply = null;
    clear($("apply-tracks"));
    $("apply-accept").disabled = true;
    if (!previous) { return; }
    window.clearTimeout(previous.timer);
    if (app.proof && !previous.sent) {
      applyPost("cancel", { preview: previous.preview }, true).catch(function () {});
    }
    if (previous.focus && previous.focus.isConnected && !previous.focus.hidden) {
      previous.focus.focus();
    } else if (app.proof) {
      $("queue-region").focus();
    }
  }

  function addPath(parent, label, path) {
    var line = el("p");
    line.appendChild(el("strong", null, label + " "));
    line.appendChild(el("bdi", { class: "mono" }, path));
    parent.appendChild(line);
  }

  function plannedText(value, field) {
    if (field === "Separate artists" && Array.isArray(value)) {
      return value.map(function (name, i) { return (i + 1) + ". " + name; }).join(" · ");
    }
    if (Array.isArray(value)) { return value.join(", "); }
    return value === null ? "Remove" : value === undefined ? "—" : value;
  }

  function applyTrack(row, only) {
    var card = el("details", { class: "apply-track", open: only });
    var summary = el("summary");
    summary.appendChild(el("bdi", { class: "mono" }, row.source));
    card.appendChild(summary);
    var location = row.location_change === "move" ? "Move to"
      : row.location_change === "rename" ? "Rename to" : "Keep at";
    addPath(card, location, row.target);
    if (row.tags.length) {
      var changes = el("table", { class: "compare apply-values", "aria-label": "Exact tag changes" });
      var head = el("tr");
      ["Field", "Now", "After Apply"].forEach(function (label) {
        head.appendChild(el("th", { scope: "col" }, label));
      });
      var thead = el("thead");
      thead.appendChild(head);
      changes.appendChild(thead);
      var rows = el("tbody");
      row.tags.forEach(function (tag) {
        var tr = el("tr");
        tr.appendChild(el("th", { scope: "row" }, tag.field));
        tr.appendChild(el("td", null, tag.before === null ? "—" : plannedText(tag.before, tag.field)));
        tr.appendChild(el("td", null, plannedText(tag.after, tag.field)));
        rows.appendChild(tr);
      });
      changes.appendChild(rows);
      card.appendChild(changes);
    }
    if (row.disc_title_note) { card.appendChild(el("p", null, row.disc_title_note)); }
    row.companions.forEach(function (move) {
      addPath(card, move.action, move.source);
      addPath(card, "To", move.target);
    });
    if (row.keep_album_images) { card.appendChild(el("p", null, "Keep the shared album images.")); }
    if (row.cover) { card.appendChild(el("p", null, row.cover)); }
    if (row.song_artists_note) { card.appendChild(el("p", null, row.song_artists_note)); }
    if (row.conductor_note) { card.appendChild(el("p", null, row.conductor_note)); }
    if (row.orchestra_note) { card.appendChild(el("p", null, row.orchestra_note)); }
    if (row.soloists_note) { card.appendChild(el("p", null, row.soloists_note)); }
    if (row.sort_names_note) { card.appendChild(el("p", null, row.sort_names_note)); }
    (row.repairs || []).forEach(function (text) { card.appendChild(el("p", null, text)); });
    row.playlists.forEach(function (playlist) {
      addPath(card, "Update playlist", playlist.name);
      playlist.entries.forEach(function (entry) {
        addPath(card, "Line " + entry.line, entry.before);
        addPath(card, "After Apply", entry.after === null ? "Remove this entry" : entry.after);
      });
    });
    return card;
  }

  function otherFiles(list) {
    var card = el("details", { class: "apply-track" });
    card.appendChild(el("summary", null,
      list.count + (list.count === 1 ? " other file" : " other files") + " in " + list.folder));
    card.appendChild(el("p", null, list.what));
    list.names.forEach(function (name) { addPath(card, "File", name); });
    return card;
  }

  async function openApply(single, button) {
    var refs = applySelection(single);
    if (!canApply() || !app.writable || app.applyOpening || !refs.length || refs.length > 256) { return; }
    if ($("confirm").open || $("apply-dialog").open) { return; }
    var note = $(single ? "apply-current-note" : "apply-selection-note");
    note.textContent = "Preparing the exact preview…";
    note.hidden = false;
    app.applyOpening = true;
    var selection = JSON.stringify(refs);
    updateApplyActions();
    $("apply-result").textContent = "";
    try {
      var plan = await applyPost("preview", { refs: refs });
      if (!canApply() || document.hidden || selection !== JSON.stringify(applySelection(single))) {
        await applyPost("cancel", { preview: plan.preview }, true);
        note.hidden = true;
        return;
      }
      app.apply = { preview: plan.preview, single: single, selection: selection, focus: button,
        verification: plan.verification, grant: null, resent: null, sent: false, timer: null,
        checking: false, verifying: false };
      $("apply-title").textContent = "Apply " + plainCount(plan.count) + " approved track" +
        (plan.count === 1 ? "" : "s");
      $("apply-backup").textContent = plainCount(plan.backup_files) + " backup files · " +
        plainCount(plan.backup_bytes) + " bytes. " + plan.undo +
        (plan.low_backup_space ? " Backup space is low." : "");
      var tracks = $("apply-tracks");
      clear(tracks);
      plan.rows.forEach(function (row) { tracks.appendChild(applyTrack(row, plan.count === 1)); });
      (plan.other_files || []).forEach(function (list) { tracks.appendChild(otherFiles(list)); });
      plan.occupied_locations.forEach(function (path) {
        addPath(tracks, "Name already in use", path);
      });
      if (plan.playlist_notice) {
        tracks.appendChild(el("p", { class: "muted" }, plan.playlist_notice));
      }
      if (plan.tag_version_note) {
        tracks.appendChild(el("p", {}, plan.tag_version_note));
      }
      if (plan.media_server_warning) {
        tracks.appendChild(el("p", {}, plan.media_server_warning));
      }
      if (plan.navidrome_warning) {
        tracks.appendChild(el("p", {}, plan.navidrome_warning));
      }
      for (const line of plan.album_years || []) {
        tracks.appendChild(el("p", { class: "muted" }, line));
      }
      if (plan.covers_note) {
        tracks.appendChild(el("p", { class: "muted" }, plan.covers_note));
      }
      $("apply-retire-note").hidden = !plan.retire_originals;
      $("apply-retire").checked = false;
      $("apply-message").textContent = "";
      $("apply-check").hidden = true;
      $("apply-verify").hidden = false;
      $("apply-verify").disabled = false;
      $("apply-verify").textContent = plan.verification === "no_check"
        ? "Prepare to confirm" : "Verify in BeatNeat";
      $("apply-dialog").showModal();
      $("apply-title").focus();
      updateApplyConfirmation();
      note.hidden = true;
    } catch (error) {
      note.textContent = error.message;
    } finally {
      app.applyOpening = false;
      updateApplyActions();
    }
  }

  function updateApplyConfirmation() {
    var current = app.apply;
    var acknowledged = $("apply-retire-note").hidden || $("apply-retire").checked;
    $("apply-accept").disabled = !current || !current.grant || current.verifying || current.sent ||
      !acknowledged || document.hidden || !app.writable;
  }

  async function readApplyVerification(current) {
    if (app.apply !== current || current.checking || current.sent || document.hidden) { return; }
    current.checking = true;
    try {
      var state = await applyPost("state", { preview: current.preview }, true);
      if (app.apply !== current) { return; }
      current.grant = state.grant;
      current.verifying = !!state.waiting;
      var verify = $("apply-verify");
      verify.hidden = !!state.grant;
      verify.disabled = !!state.waiting;
      $("apply-message").textContent = state.grant ? "Ready. Confirm and apply when you have reviewed every change."
        : state.waiting ? "Complete verification in BeatNeat's desktop window."
          : "Verification is required. Try again, or apply in the desktop.";
      if (state.waiting || state.grant) {
        var delay = state.waiting ? 1200 : Math.max(1000, Math.min(15000, (state.expires_in + 1) * 1000));
        current.timer = window.setTimeout(function () { readApplyVerification(current); }, delay);
      }
    } catch (error) {
      if (app.apply !== current) { return; }
      current.grant = null;
      current.verifying = false;
      $("apply-message").textContent = error.message;
    } finally {
      current.checking = false;
      updateApplyConfirmation();
    }
  }

  async function requestApplyVerification() {
    var current = app.apply;
    if (!current || current.verifying || current.sent) { return; }
    current.verifying = true;
    $("apply-verify").disabled = true;
    updateApplyConfirmation();
    try {
      await applyPost("verify", { preview: current.preview });
      await readApplyVerification(current);
    } catch (error) {
      if (app.apply !== current) { return; }
      current.verifying = false;
      $("apply-message").textContent = error.message;
      $("apply-verify").disabled = false;
    }
  }

  function showApplyAttempt(result) {
    if (result.status === "recorded" && result.job) {
      closeApply();
      app.checked.clear();
      updateBulk();
      $("apply-result").textContent = "Apply started. Checking the selected files.";
      $("apply-result").focus();
      loadJobs();
      reload();
    } else {
      $("apply-message").textContent = result.status === "failed"
        ? "Apply could not start. Check desktop Activity before previewing again."
        : "The result is still being checked. Check this Apply again or open desktop Activity.";
      $("apply-check").hidden = false;
    }
  }

  async function confirmApply() {
    if ($("apply-accept").disabled) { return; }
    var current = app.apply;
    if (!current || !current.grant) { return; }
    current.sent = true;
    updateApplyConfirmation();
    var reference = { preview: current.preview, grant: current.grant };
    current.resent = reference;
    try {
      var outcome = await applyPost("confirm", { preview: reference.preview, grant: reference.grant,
        retire_originals: !$("apply-retire-note").hidden && $("apply-retire").checked });
      if (app.apply === current) { showApplyAttempt(outcome); } else { loadJobs(); }
    } catch (error) {
      if (app.apply !== current) { return; }
      $("apply-message").textContent = error.message + " Check Apply status before trying again.";
      $("apply-check").hidden = false;
    }
  }

  async function checkApplyAttempt() {
    var current = app.apply;
    if (!current || !current.resent) { return; }
    var button = $("apply-check");
    button.disabled = true;
    try {
      var result = await applyPost("attempt", current.resent, true);
      if (app.apply === current) { showApplyAttempt(result); }
    } catch (error) {
      if (app.apply === current) { $("apply-message").textContent = error.message; }
    } finally {
      button.disabled = false;
    }
  }

  // -- counts and the rail ------------------------------------------------------------------

  function buildRail() {
    var host = $("rail-groups");
    clear(host);
    app.session.facet_groups.forEach(function (group) {
      var fieldset = el("fieldset");
      fieldset.appendChild(el("legend", null, group[1]));
      group[2].forEach(function (facet) {
        var label = el("label");
        var box = el("input", { type: "checkbox", value: facet[0] });
        box.checked = app.query.facets.indexOf(facet[0]) >= 0;
        box.addEventListener("change", function () {
          var at = app.query.facets.indexOf(facet[0]);
          if (box.checked && at < 0) { app.query.facets.push(facet[0]); }
          if (!box.checked && at >= 0) { app.query.facets.splice(at, 1); }
          app.checked.clear();
          reload();
        });
        label.appendChild(box);
        label.appendChild(document.createTextNode(facet[1]));
        label.appendChild(el("span", { class: "count", "data-count": facet[0] }));
        fieldset.appendChild(label);
      });
      host.appendChild(fieldset);
    });
  }

  function loadCounts() {
    if (app.countsAbort) { app.countsAbort.abort(); }
    var controller = new AbortController();
    app.countsAbort = controller;
    api("/review/api/counts?" + queryString(), { signal: controller.signal, background: true })
      .then(function (result) {
        if (controller !== app.countsAbort) { return; }
        if (result.loading) {
          $("rail-note").textContent = "Counting the queue…";
          window.setTimeout(loadCounts, 3000);
          return;
        }
        $("rail-note").textContent = result.current ? "" : "Counts are being updated…";
        document.querySelectorAll("[data-count]").forEach(function (node) {
          var key = node.getAttribute("data-count");
          node.textContent = plainCount(result.counts[key]);
        });
      })
      .catch(function () { /* counts stay as they were */ });
  }

  // -- jobs ---------------------------------------------------------------------------------

  function loadJobs() {
    window.clearTimeout(app.jobsTimer);
    api("/review/api/jobs", { background: true }).then(function (result) {
      var list = $("jobs-list");
      clear(list);
      $("jobs-note").textContent = result.jobs.length
        ? (canControlJobs() ? "" : "View only: controlling jobs from the browser is off in Settings.")
        : "No job is running or recent.";
      result.jobs.forEach(function (job) { list.appendChild(jobElement(job)); });
      if (!document.hidden && result.jobs.some(function (job) {
        return job.apply_reference && job.status === "running";
      })) {
        app.jobsTimer = window.setTimeout(loadJobs, 1800);
      }
    }).catch(function () {
      $("jobs-note").textContent = "Jobs could not be read. The last update stays shown.";
    });
  }

  function jobElement(job) {
    var li = el("li", { class: "job" });
    var head = el("div", { class: "job-head" });
    head.appendChild(el("strong", null, job.title));
    head.appendChild(el("span", { class: "muted" }, statusWord(job.status)));
    li.appendChild(head);
    var bar = el("progress", { max: 100 });
    if (job.percent !== null && job.percent !== undefined) { bar.value = job.percent; }
    bar.setAttribute("aria-label", job.title + " progress");
    li.appendChild(bar);
    li.appendChild(el("p", { class: "muted" }, progressText(job)));
    if (job.apply_message) {
      li.appendChild(el("p", null, job.apply_message));
      li.appendChild(el("p", { class: "muted" }, "Reference " + job.apply_reference));
    }
    var actions = el("div", { class: "job-actions" });
    [["pause", "Pause"], ["continue", "Continue"], ["cancel", "Cancel"]].forEach(function (pair) {
      if (job.controls[pair[0]]) {
        var style = job.writes && pair[0] === "continue" ? "button writes" : "button";
        var button = el("button", { type: "button", class: style }, pair[1]);
        button.addEventListener("click", function () { controlJob(job, pair[0]); });
        actions.appendChild(button);
      }
    });
    if (job.continue_in_desktop) {
      actions.appendChild(el("span", { class: "muted" }, job.apply_reference
        ? "To apply any remaining tracks, confirm a new preview in desktop Review."
        : "Continue this job in BeatNeat's desktop: it needs a new confirmation."));
    }
    li.appendChild(actions);
    return li;
  }

  // "X of Y tracks done · N%", the time left while it runs, "Counting… X so far" while the
  // whole scope is still being counted.
  function progressText(job) {
    var parts = [];
    var known = function (value) { return value !== null && value !== undefined; };
    if (known(job.total)) {
      var percent = known(job.percent) ? job.percent
        : (job.total ? 100 * (job.done || 0) / job.total : 0);
      parts.push((job.done || 0).toLocaleString() + " of " + job.total.toLocaleString() + " " +
        (job.unit || "items") + " done · " + Math.floor(percent) + "%");
    } else if (job.counting) {
      parts.push("Counting… " + (job.done || 0).toLocaleString() + " so far");
    } else if (known(job.percent)) {
      parts.push(Math.floor(job.percent) + "%");
    }
    if (job.status === "running") {
      if (job.eta_seconds) { parts.push("about " + duration(job.eta_seconds) + " left"); }
      else if (!job.counting) { parts.push("Estimating…"); }
    }
    if (job.stage) { parts.push(job.stage); }
    return parts.join(" · ");
  }

  function statusWord(status) {
    return { queued: "Waiting", running: "Running", paused: "Paused", completed: "Finished",
      failed: "Failed", refused: "Refused", cancelled: "Cancelled", interrupted: "Interrupted"
    }[status] || status;
  }
  function duration(seconds) {
    var minutes = Math.round(seconds / 60);
    if (minutes < 1) { return "1 min"; }
    if (minutes < 60) { return minutes + " min"; }
    return Math.floor(minutes / 60) + " h " + (minutes % 60) + " min";
  }

  // A shared playlist can require a whole batch to be put back when Bulk Apply stops.
  async function controlJob(job, action) {
    var stopped = job.status === "paused" || (job.apply_reference && job.status === "interrupted");
    var when = stopped ? "now" : "at its next safe point";
    var effect = job.writes
      ? "No more files are written. The files already written stay written, and Undo can " +
        "still put them back."
      : "Nothing it has already finished is undone.";
    if (job.apply_reference) {
      effect = stopped
        ? "This Apply cannot continue. See desktop Activity for the result."
        : "Written files keep their Undo in Activity. If a shared playlist requires it, " +
          "the whole batch is put back.";
    }
    if (action === "cancel" && !(await confirmDialog(
      "Cancel this job?",
      job.title + " ends " + when + " and its progress is discarded. " + effect,
      [job.title], "", "Cancel job"
    ))) { return; }
    api("/review/api/jobs/" + encodeURIComponent(job.ref) + "/control",
      { method: "POST", body: { action: action, confirmed: action === "cancel" } })
      .then(function (result) {
        var message = result.message || statusWord(result.job.status);
        if (job.apply_reference && action === "pause" && result.outcome === "requested") {
          message = "Pause requested. Confirm any remaining tracks in desktop Review.";
        }
        announce(job.title + ": " + message);
        loadJobs();
      }).catch(function (error) { announce(error.message); });
  }

  // -- the update feed ------------------------------------------------------------------------

  function startFeed() {
    if (app.feed || document.hidden || !app.proof) { return; }
    var controller = new AbortController();
    app.feed = controller;
    fetch("/review/api/events", {
      headers: { "X-Review-Proof": app.proof, "X-Review-Background": "1", "Accept": "application/x-ndjson" },
      credentials: "same-origin", cache: "no-store", signal: controller.signal
    }).then(function (response) {
      if (response.status === 401) {
        return response.json().then(function (body) { signedOut(body.message); });
      }
      if (!response.ok || !response.body) { throw new Error("feed"); }
      app.feedDelay = 1000;
      var reader = response.body.getReader();
      var decoder = new TextDecoder();
      var buffer = "";
      function pump() {
        return reader.read().then(function (chunk) {
          if (chunk.done) { return; }
          buffer += decoder.decode(chunk.value, { stream: true });
          var lines = buffer.split("\n");
          buffer = lines.pop();
          lines.forEach(function (line) { if (line) { feedEvent(JSON.parse(line)); } });
          return pump();
        });
      }
      return pump();
    }).catch(function () { /* reconnect below */ }).then(function () {
      if (app.feed === controller) { app.feed = null; }
      if (app.proof && !document.hidden) {
        window.setTimeout(startFeed, app.feedDelay);
        app.feedDelay = Math.min(30000, app.feedDelay * 2);
      }
    });
  }

  function stopFeed() {
    if (app.feed) { app.feed.abort(); app.feed = null; }
  }

  function feedEvent(event) {
    if (event.type === "ended") {
      api("/review/api/session").catch(function () { /* signedOut shows why */ });
      return;
    }
    if (event.type !== "revision") { return; }
    showWriter({ writes_accepted: event.writes_accepted,
      message: event.writes_accepted ? null : "Another BeatNeat window or server is writing now. " +
        "You can read Review; decisions wait until this server writes again." });
    if (app.revision && event.revision !== app.revision) {
      loadCounts();
      loadJobs();
      if (app.rows.length <= 50 && !app.deciding) {
        // A decision made in another window shows here at once on the first page.
        reload();
        if (app.selected) { loadDetail(app.selected); }
      } else {
        $("updated-banner").hidden = false;
      }
    }
  }

  document.addEventListener("visibilitychange", function () {
    if (app.apply) {
      window.clearTimeout(app.apply.timer);
      app.apply.grant = null;
    }
    updateApplyConfirmation();
    if (document.hidden) {
      stopFeed();
      window.clearTimeout(app.jobsTimer);
    } else if (app.proof && $("review").hidden === false) {
      startFeed(); loadCounts(); loadJobs();
      if (app.apply) { readApplyVerification(app.apply); }
    }
  });
  window.addEventListener("pagehide", function () { closeApply(); forgetApply(); });
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) { location.reload(); }
  });

  // -- keys ---------------------------------------------------------------------------------

  function typing(target) {
    if (!target) { return false; }
    var tag = target.tagName;
    return tag === "INPUT" && target.type !== "checkbox" || tag === "TEXTAREA" ||
      tag === "SELECT" || target.isContentEditable;
  }

  document.addEventListener("keydown", function (event) {
    if (!app.session || !app.session.shortcuts || $("review").hidden) { return; }
    if (event.ctrlKey || event.altKey || event.metaKey || event.isComposing) { return; }
    if ($("confirm").open || $("apply-dialog").open || typing(event.target)) { return; }
    if (!$("review").contains(document.activeElement) && document.activeElement !== document.body) { return; }
    var key = event.key.toLowerCase();
    var decision = { a: "approve", k: "keep", s: "skip", u: "undo" }[key];
    if (key === "k" && app.session.k_key === "previous") { decision = null; key = "p"; }
    if (decision) {
      if (event.repeat) { return; }
      var button = document.querySelector("[data-action='" + decision + "']");
      if (button && !button.disabled && !button.hidden) { event.preventDefault(); decide(decision); }
      return;
    }
    if (key === "j") { event.preventDefault(); move(1); }
    if (key === "p") { event.preventDefault(); move(-1); }
  });

  // -- wiring ---------------------------------------------------------------------------------

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[role='tab']").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("[role='tab']").forEach(function (other) {
          other.setAttribute("aria-selected", other === tab ? "true" : "false");
        });
        app.query.state = tab.getAttribute("data-state");
        app.checked.clear();
        reload();
      });
    });
    var searchTimer = null;
    $("search").addEventListener("input", function () {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(function () { app.query.q = $("search").value.trim(); reload(); }, 300);
    });
    $("search-form").addEventListener("submit", function (event) { event.preventDefault(); });
    $("sort").addEventListener("change", function () { app.query.sort = $("sort").value; reload(); });
    $("descending").addEventListener("change", function () { app.query.desc = $("descending").checked; reload(); });
    $("clear-filters").addEventListener("click", function () {
      app.query.facets = [];
      buildRail();
      reload();
    });
    $("load-more").addEventListener("click", loadMore);
    $("refresh-queue").addEventListener("click", function () { reload(); });
    $("check-page").addEventListener("change", function () {
      var on = $("check-page").checked;
      app.rows.slice(0, 50).forEach(function (row) {
        if (on) { app.checked.add(row.ref); } else { app.checked.delete(row.ref); }
      });
      renderRows(false);
    });
    $("bulk-clear").addEventListener("click", function () { app.checked.clear(); renderRows(false); });
    $("apply-selected").addEventListener("click", function () { openApply(false, this); });
    $("apply-current").addEventListener("click", function () { openApply(true, this); });
    $("apply-dialog").addEventListener("close", forgetApply);
    $("apply-close").addEventListener("click", closeApply);
    $("apply-verify").addEventListener("click", requestApplyVerification);
    $("apply-retire").addEventListener("change", updateApplyConfirmation);
    $("apply-accept").addEventListener("click", confirmApply);
    $("apply-check").addEventListener("click", checkApplyAttempt);
    document.querySelectorAll("[data-bulk]").forEach(function (button) {
      button.addEventListener("click", function () { bulk(button.getAttribute("data-bulk")); });
    });
    document.querySelectorAll("[data-action]").forEach(function (button) {
      button.addEventListener("click", function () {
        var action = button.getAttribute("data-action");
        if (action === "next") { move(1); } else if (action === "previous") { move(-1); } else { decide(action); }
      });
    });
    $("back-to-queue").addEventListener("click", function () {
      document.querySelector(".review").classList.remove("inspecting");
      var row = document.querySelector('#queue-rows tr[aria-selected="true"]');
      if (row) { row.focus(); } else { $("queue-region").focus(); }
    });
    $("sign-out").addEventListener("click", function () {
      api("/review/session/sign-out", { method: "POST", body: {} })
        .catch(function () { /* signed out either way */ })
        .then(function () { signedOut("You signed out of Review. Open Review again from BeatNeat."); });
    });
    boot();
  });
})();
