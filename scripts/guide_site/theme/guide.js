"use strict";
(() => {
  const get = id => document.getElementById("bn-" + id);
  const root = new URL("../", document.currentScript.src);
  const dialog = get("search");
  const input = get("query");
  const status = get("status");
  const results = get("results");
  const theme = get("theme");
  const menu = get("menu");

  function applyTheme(dark) {
    document.documentElement.dataset.theme = dark ? "midnight" : "daylight";
    const next = dark ? "Daylight" : "Midnight";
    theme.textContent = next;
    theme.title = "Switch to " + next;
    document.querySelectorAll("picture source").forEach(source => {
      source.media = dark ? "all" : "not all";
    });
  }
  let mode;
  try { mode = localStorage.getItem("beatneat-guide"); } catch { /* file storage may be disabled */ }
  applyTheme(mode ? mode === "midnight" : matchMedia("(prefers-color-scheme: dark)").matches);
  theme.onclick = () => {
    applyTheme(document.documentElement.dataset.theme !== "midnight");
    try { localStorage.setItem("beatneat-guide", document.documentElement.dataset.theme); }
    catch { /* A disabled store still allows theme switching. */ }
  };

  function showMenu(visible) {
    menu.setAttribute("aria-expanded", String(visible));
    get("chapters").classList.toggle("open", visible);
  }
  menu.onclick = () => showMenu(menu.getAttribute("aria-expanded") !== "true");
  get("chapters").onclick = () => showMenu(false);

  // Generated anchors are sometimes adjacent to a heading or summary inside a paragraph.
  function followFragment() {
    let id;
    try { id = decodeURIComponent(location.hash.slice(1)); } catch { return; }
    if (!id) return;
    let target = document.getElementById(id);
    if (!target) return;
    if (target.matches("a[id]:empty")) {
      const anchor = target.parentElement.matches("p") ? target.parentElement : target;
      target = anchor.nextElementSibling || target;
    }
    let ancestor = target;
    while (ancestor) {
      if (ancestor.tagName === "DETAILS") ancestor.open = true;
      ancestor = ancestor.parentElement;
    }
    target.scrollIntoView({block: "start"});
  }
  window.addEventListener("hashchange", followFragment);
  window.addEventListener("load", followFragment);

  const headings = document.querySelectorAll("article h2, article h3");
  const toc = get("contents");
  if (headings.length) {
    const title = document.createElement("h2");
    title.textContent = "On this page";
    toc.append(title);
    for (const heading of headings) {
      const id = heading.id || heading.previousElementSibling?.querySelector("a[id]")?.id;
      if (!id) continue;
      const link = document.createElement("a");
      link.textContent = heading.textContent.trim();
      link.href = "#" + id;
      if (heading.tagName === "H3") link.className = "sub";
      toc.append(link);
    }
  }

  // Ordinary, local scripts work on file:// without a server, workers or cross-origin requests.
  const normalize = text => text.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "");
  let index;
  let loading = false;
  function openSearch() {
    showMenu(false);
    dialog.showModal();
    input.focus();
    input.select();
    if (index) { search(); return; }
    if (loading) return;
    loading = true;
    status.textContent = "Opening the guide index…";
    const script = document.createElement("script");
    script.src = new URL("guide/search.js", root);
    script.onload = () => {
      index = window.guideEntries.map(([path, page, heading, body]) => ({
        path, page, heading, body, title: normalize(heading), text: normalize(body)
      }));
      delete window.guideEntries;
      search();
    };
    script.onerror = () => {
      loading = false;
      status.textContent = "The index is missing. Open the guide from its complete folder.";
    };
    document.head.append(script);
  }

  function search() {
    if (!index) return;
    results.replaceChildren();
    const query = normalize(input.value.trim());
    if (!query) {
      status.textContent = "Try “Undo”, “first release” or a setting name.";
      return;
    }
    const words = query.split(/\s+/);
    const hits = [];
    for (const row of index) {
      if (!words.every(word => row.title.includes(word) || row.text.includes(word))) continue;
      const rank = row.title === query ? 0 : row.title.includes(query) ? 1 :
        words.every(word => row.title.includes(word)) ? 2 : row.text.includes(query) ? 3 : 4;
      hits.push({row, rank});
    }
    hits.sort((a, b) => a.rank - b.rank);
    status.textContent = hits.length ? (hits.length > 40 ? "First 40 of " : "") +
      hits.length + (hits.length === 1 ? " result" : " results") : "No matches. Try fewer words.";
    for (const {row} of hits.slice(0, 40)) {
      const link = document.createElement("a");
      link.href = new URL(row.path, root);
      link.onclick = () => {
        dialog.close();
        if (location.href === link.href) followFragment();
      };
      const category = document.createElement("small");
      category.textContent = row.page;
      const label = document.createElement("strong");
      label.textContent = row.heading;
      const start = Math.max(0, row.text.indexOf(words[0]) - 45);
      const excerpt = row.body.slice(start, start + 155);
      link.append(category, label, (start ? "…" : "") + excerpt +
        (row.body.length > start + 155 ? "…" : ""));
      results.append(link);
    }
  }
  let timer;
  input.oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(search, 80);
  };
  input.onkeydown = event => {
    if (event.key === "Enter") results.querySelector("a")?.click();
    if (event.key === "ArrowDown") results.querySelector("a")?.focus();
  };
  get("find").onclick = openSearch;
  get("dismiss").onclick = () => dialog.close();
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") showMenu(false);
    if (event.key === "/" && !dialog.open && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      openSearch();
    }
  });
})();
