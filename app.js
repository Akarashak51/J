"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const TABS = [["new", "New"], ["saved", "Saved"], ["applied", "Applied"], ["skipped", "Skipped"], ["seen", "Seen earlier"], ["all", "All history"]];
  const EMPTY = {
    new: ["No new jobs right now", "Press Run search. New jobs appear here once; older ones move to the other tabs."],
    saved: ["Nothing saved yet", "Use Save for later on a job you want to come back to."],
    applied: ["Nothing marked as applied", "Mark a job as Applied after you send your application."],
    skipped: ["Nothing skipped", "Skipped jobs stay here, out of your way."],
    seen: ["No earlier jobs", "Jobs you looked at and left alone move here at your next search."],
    all: ["No jobs yet", "Choose your roles and countries, then press Run search."],
  };
  const EXP = [[0, "Fresher (0 years)"], [1, "Up to 1 year"], [2, "Up to 2 years"], [3, "Up to 3 years"], [4, "Up to 4 years"], [5, "Up to 5 years"]];
  const DAYS = [[1, "1 day"], [2, "2 days"], [3, "3 days"], [4, "4 days"], [5, "5 days"]];

  const S = { csrf: "", me: null, meta: null, profile: null, summary: null, tab: "new", page: 1, pages: 1, busy: false, countryQ: "", companyQ: "" };
  let draft = null; // the settings on screen (saved when you press Run search or Save settings)
  let listToken = 0;

  // ---- tiny helpers ----
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === false || v == null) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    kids.flat().forEach((c) => { if (c != null && c !== false) el.append(c); });
    return el;
  }
  const has = (list, x) => list.some((y) => y.toLowerCase() === x.toLowerCase());
  function toast(text) {
    const t = $("toast");
    t.textContent = text;
    t.hidden = false;
    clearTimeout(toast.t);
    toast.t = setTimeout(() => { t.hidden = true; }, 4000);
  }
  function say(text, bad) {
    $("rstatus").textContent = text;
    $("rstatus").className = "status" + (bad ? " bad" : "");
  }
  function banner(text) {
    $("msg").hidden = !text;
    $("msg").textContent = text || "";
  }

  async function api(method, url, body) {
    const opts = { method, headers: { "X-CSRF-Token": S.csrf } };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const res = await fetch(url, opts);
    let out = {};
    try { out = await res.json(); } catch (e) { /* empty body */ }
    if (res.status === 401) { location.replace("/login"); throw new Error("Signed out"); }
    if (!res.ok) throw new Error(out.error || "The server refused that. Reload the page and try again.");
    return out;
  }

  // ---- profile header ----
  function initials(name) {
    return (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join("") || "?";
  }
  function paintAvatar(el, user) {
    el.replaceChildren();
    if (user.picture) {
      const img = h("img", { src: user.picture, alt: "", referrerpolicy: "no-referrer" });
      img.onerror = () => { el.replaceChildren(initials(user.name)); };
      el.append(img);
    } else el.append(initials(user.name));
  }
  function paintUser() {
    const u = S.me;
    $("who-name").textContent = u.name;
    $("p-name").textContent = u.name;
    $("p-email").textContent = u.email;
    paintAvatar($("avatar"), u);
    paintAvatar($("avatar2"), u);
  }

  // ---- settings panel ----
  function fillSelect(sel, options, value) {
    sel.replaceChildren(...options.map(([v, t]) => new Option(t, String(v))));
    if (!options.some((o) => String(o[0]) === String(value))) sel.append(new Option(String(value), String(value)));
    sel.value = String(value);
  }
  function renderRoles() {
    const box = $("roles");
    box.replaceChildren();
    const presets = S.meta.role_groups.flatMap((g) => g.roles);
    const extra = draft.roles.filter((r) => !has(presets, r));
    const groups = S.meta.role_groups.concat(extra.length ? [{ group: "Your own roles", roles: extra }] : []);
    groups.forEach((g) => {
      box.append(h("div", { class: "group-name" }, g.group));
      box.append(h("div", { class: "chips" }, g.roles.map((r) => {
        const on = has(draft.roles, r);
        return h("button", { type: "button", class: "chip", "aria-pressed": String(on), onclick: () => {
          if (on) draft.roles = draft.roles.filter((x) => x.toLowerCase() !== r.toLowerCase());
          else if (draft.roles.length >= S.meta.max_roles) { say("You can choose up to " + S.meta.max_roles + " roles.", true); return; }
          else draft.roles.push(r);
          renderRoles();
        } }, r);
      })));
    });
    $("roles-count").textContent = draft.roles.length + " of " + S.meta.max_roles;
  }
  function addCustomRole() {
    const input = $("custom-role");
    input.value.split(",").map((x) => x.trim().replace(/\s+/g, " ")).filter(Boolean).forEach((r) => {
      if (!has(draft.roles, r) && draft.roles.length < S.meta.max_roles) draft.roles.push(r);
    });
    input.value = "";
    renderRoles();
  }

  function renderCountries() {
    const q = S.countryQ.trim().toLowerCase();
    const all = S.meta.countries.filter((c) => !q || c.name.toLowerCase().includes(q) || c.code.toLowerCase() === q);
    const box = $("atlas");
    box.replaceChildren();
    const make = (c) => {
      const on = draft.countries.includes(c.name);
      return h("button", { type: "button", class: "country", "aria-pressed": String(on), title: c.name, onclick: () => {
        draft.countries = on ? draft.countries.filter((x) => x !== c.name) : draft.countries.concat(c.name);
        renderCountries();
      } }, h("b", {}, c.code), c.name);
    };
    const section = (title, list, regionButtons) => {
      if (!list.length) return;
      const head = h("div", { class: "group-name" }, h("span", {}, title));
      if (regionButtons) {
        const names = list.map((c) => c.name);
        head.append(h("span", {},
          h("button", { type: "button", class: "btn link small", onclick: () => { draft.countries = [...new Set(draft.countries.concat(names))]; renderCountries(); } }, "Select all"),
          h("button", { type: "button", class: "btn link small", onclick: () => { draft.countries = draft.countries.filter((n) => !names.includes(n)); renderCountries(); } }, "Clear")));
      }
      box.append(head, h("div", { class: "chips" }, list.map(make)));
    };
    if (!q) section("Popular", all.filter((c) => c.popular), false);
    S.meta.regions.forEach((r) => section(r, all.filter((c) => c.region === r), true));
    if (!all.length) box.append(h("div", { class: "count-line" }, "No country matches that search."));
    const n = draft.countries.length;
    $("country-count").textContent = n ? n + " chosen" : "any country";
  }

  function renderCompanies() {
    const q = S.companyQ.trim().toLowerCase();
    const chosen = new Set(draft.companies);
    const box = $("companies");
    box.replaceChildren();
    S.meta.companies.filter((c) => !q || c.toLowerCase().includes(q)).forEach((name) => {
      const cb = h("input", { type: "checkbox" });
      cb.checked = chosen.has(name);
      cb.onchange = () => {
        draft.companies = cb.checked ? draft.companies.concat(name) : draft.companies.filter((x) => x !== name);
        paintCompanyCount();
      };
      box.append(h("label", {}, cb, name));
    });
    paintCompanyCount();
  }
  function paintCompanyCount() {
    const total = S.meta.companies.length;
    $("company-count").textContent = draft.companies.length + " of " + total + " chosen";
  }

  function readDraft() {
    draft.max_exp = Number($("s_exp").value);
    draft.days = Number($("s_days").value);
    draft.grad_year = $("s_year").value === "" ? null : Number($("s_year").value);
    draft.include_internships = $("s_intern").checked;
    draft.include_unspecified_batch = $("s_unspec").checked;
    return draft;
  }
  function paintDraft() {
    fillSelect($("s_exp"), EXP, draft.max_exp);
    fillSelect($("s_days"), DAYS, draft.days);
    fillSelect($("s_year"), [["", "Any year (no filtering)"]].concat(S.meta.years.map((y) => [y, y + " graduates"])), draft.grad_year == null ? "" : draft.grad_year);
    $("s_intern").checked = !!draft.include_internships;
    $("s_unspec").checked = !!draft.include_unspecified_batch;
    $("s_unspec_label").hidden = draft.grad_year == null;
    renderRoles();
    renderCountries();
    renderCompanies();
  }

  // ---- search ----
  function setBusy(on) {
    S.busy = on;
    ["run", "save"].forEach((id) => { $(id).disabled = on; });
    document.querySelectorAll("#setup select, #setup input[type=checkbox], #setup .chip, #setup .country, #add-role").forEach((el) => { el.disabled = on; });
  }
  let pollFailures = 0;
  async function poll() {
    let s;
    try { s = await api("GET", "/api/search/status"); pollFailures = 0; } catch (e) {
      // The host may be restarting the server for a moment (the browser sees 502/503). Keep trying instead of giving up.
      if (e.message === "Signed out") return;
      pollFailures += 1;
      if (pollFailures <= 40) {
        setBusy(true);
        say("Reconnecting to the server (try " + pollFailures + " of 40)...");
        setTimeout(poll, Math.min(1500 * pollFailures, 8000));
        return;
      }
      setBusy(false);
      say("The server is not reachable. Reload the page in a minute.", true);
      return;
    }
    if (s.running) {
      sessionStorage.setItem("ja-running", "1");
      setBusy(true);
      $("progress").hidden = false;
      const pct = s.total ? Math.round((100 * s.done) / s.total) : 0;
      $("bar").style.width = pct + "%";
      say(s.queued ? "Waiting for another search to finish..." : s.total ? "Searching " + s.done + " of " + s.total + " (" + pct + "%)" : "Starting the search...");
      setTimeout(poll, 1200);
      return;
    }
    setBusy(false);
    $("progress").hidden = true;
    if (sessionStorage.getItem("ja-running")) {
      sessionStorage.removeItem("ja-running");
      if (!s.finished_at) { say("The server restarted during your search, so it was stopped. Press Run search again (pick fewer roles or companies if it keeps happening).", true); return; }
      if (s.error) say("Last search failed: " + s.error, true);
      else {
        say("");
        await loadSummary();
        if (S.tab === "all" && S.summary.counts.new) S.tab = "new";   // after a first search, show what is new
        renderTabs();
        await loadJobs();
        const l = S.summary.last_run;
        if (l) { $("done").hidden = false; $("done").textContent = "Search finished: " + l.new_jobs + " new job(s), " + Math.max(0, l.found - l.new_jobs) + " you had seen before."; }
      }
      return;
    }
    say(s.error ? "Last search failed: " + s.error : "", !!s.error);
  }
  async function runSearch() {
    readDraft();
    if (!draft.roles.length) { say("Choose at least one role first.", true); return; }
    if (!draft.companies.length) { say("Tick at least one company first (or press Select all).", true); return; }
    setBusy(true);
    say("Starting...");
    $("done").hidden = true;
    try {
      const r = await api("POST", "/api/search", { settings: draft });
      S.profile = JSON.parse(JSON.stringify(draft));
      if (!r.started && r.reason !== "already running") {
        setBusy(false);
        say("A search finished a moment ago. Change a setting, or wait a minute, then press Run search again.");
        return;
      }
      sessionStorage.setItem("ja-running", "1");
      poll();
    } catch (e) { setBusy(false); say(e.message, true); }
  }
  async function saveSettings() {
    readDraft();
    if (!draft.roles.length) { say("Choose at least one role first.", true); return; }
    if (!draft.companies.length) { say("Tick at least one company first (or press Select all).", true); return; }
    try {
      await api("PUT", "/api/profile", { settings: draft });
      S.profile = JSON.parse(JSON.stringify(draft));
      say("Settings saved. The list now shows only your chosen countries.");
      S.page = 1;
      await refreshAll();
    } catch (e) { say(e.message, true); }
  }

  // ---- jobs list ----
  function badge(text, cls) { return h("span", { class: "b " + (cls || "") }, text); }
  const isUrl = (u) => /^https?:\/\//i.test(u || "");
  async function setStatus(job, status) {
    try { await api("POST", "/api/jobs/status", { job_key: job.job_key, status }); banner(""); await Promise.all([loadSummary(), loadJobs()]); }
    catch (e) { banner("Could not save that: " + e.message); }
  }
  function card(j) {
    const gy = (S.summary.last_run && S.summary.last_run.profile && S.summary.last_run.profile.grad_year) || draft.grad_year || "";
    const title = isUrl(j.url) ? h("a", { href: j.url, target: "_blank", rel: "noopener noreferrer" }, j.title) : j.title;
    const badges = [badge(j.match === "exact" ? "Exact title" : "Related title", j.match === "exact" ? "ok" : ""), badge(j.job_type === "internship" ? "Internship" : "Full-time")];
    if (j.countries.length) j.countries.forEach((c) => badges.push(badge(c, "geo")));
    else if (j.geo === "remote") badges.push(badge("Remote - no country named", "geo"));
    else badges.push(badge("Location unclear", "warn"));
    if (j.min_years != null && j.min_years > 0) badges.push(badge("Asks for " + j.min_years + "+ yrs", "warn"));
    else if (j.experience === "fit") badges.push(badge("Experience fits", "ok"));
    else badges.push(badge(j.desc_read ? "Experience not stated" : "Experience unverified", "warn"));
    if (j.date_kind !== "published") badges.push(badge("Date approximate", "warn"));
    if (j.batch === "yes") badges.push(badge("Open to " + gy + " graduates", "ok"));
    else if (j.batch === "internship") badges.push(badge("Internship - open to students", "ok"));
    else if (j.batch === "unspecified") badges.push(badge("Graduation year not mentioned", "warn"));
    else if (j.batch === "unverified") badges.push(badge("Graduation year unverified", "warn"));
    if (S.tab === "all" && j.status !== "new") badges.push(badge({ seen: "Seen earlier", saved: "Saved", applied: "Applied", skipped: "Skipped" }[j.status] || j.status, j.status === "applied" ? "ok" : ""));
    if (j.times_seen > 1) badges.push(badge("Seen in " + j.times_seen + " searches"));
    if (!j.still_listed) badges.push(badge("Not in the latest search - may be closed", "warn"));
    j.roles.forEach((r) => badges.push(badge("for: " + r)));

    const actions = h("div", { class: "actions" });
    const target = j.apply_url || j.url;
    if (isUrl(target)) actions.append(h("a", { class: "btn small apply", href: target, target: "_blank", rel: "noopener noreferrer" }, "Apply"));
    const defs = j.status === "new" || j.status === "seen" ? [["applied", "Applied"], ["saved", "Save for later"], ["skipped", "Skip"]]
      : j.status === "saved" ? [["applied", "Applied"], ["skipped", "Skip"], ["new", "Back to New"]] : [["new", "Back to New"]];
    defs.forEach(([st, label]) => actions.append(h("button", { type: "button", class: "btn small", onclick: () => setStatus(j, st) }, label)));
    let descBox = null;
    if (j.desc_read) {
      const btn = h("button", { type: "button", class: "btn small", "aria-expanded": "false" }, "Show description");
      btn.onclick = async () => {
        if (descBox) { descBox.remove(); descBox = null; btn.textContent = "Show description"; btn.setAttribute("aria-expanded", "false"); return; }
        try {
          const r = await api("POST", "/api/jobs/description", { job_key: j.job_key });
          descBox = h("div", { class: "desc" }, r.description || "No description was saved for this job.");
          d.append(descBox);
          btn.textContent = "Hide description";
          btn.setAttribute("aria-expanded", "true");
        } catch (e) { banner(e.message); }
      };
      actions.append(btn);
    }
    const d = h("article", { class: "job" + (j.status === "new" ? " new" : "") },
      h("h3", {}, title),
      h("div", { class: "meta" }, [j.company, j.location || "location n/a", j.age_text, "via " + j.source].join("  |  ")),
      h("div", { class: "badges" }, badges),
      j.note ? h("div", { class: "note" }, j.note) : null,
      j.batch_note ? h("div", { class: "quote" }, "The posting says: \"" + j.batch_note + "\"") : null,
      actions);
    return d;
  }

  function filters() {
    const p = new URLSearchParams({ tab: S.tab, page: String(S.page), q: $("q").value.trim(), company: $("f_company").value, role: $("f_role").value,
      country: $("f_country").value, type: $("f_type").value, exp: $("f_exp").value, match: $("f_match").value, batch: $("f_batch").value, sort: $("f_sort").value });
    [...p.keys()].forEach((k) => { if (p.get(k) === "") p.delete(k); });
    return p;
  }
  async function loadJobs() {
    const token = ++listToken;
    const list = $("list");
    if (!list.children.length) list.append(h("div", { class: "skeleton" }), h("div", { class: "skeleton" }));
    let r;
    try { r = await api("GET", "/api/jobs?" + filters()); } catch (e) { if (token === listToken) banner(e.message); return; }
    if (token !== listToken) return; // a newer request is on its way
    S.pages = r.pages;
    if (S.page > r.pages) { S.page = r.pages; return loadJobs(); }
    list.replaceChildren();
    if (!r.jobs.length) {
      const filtered = filters().size > 3;
      const [t, s] = filtered && S.summary.counts[S.tab] ? ["No jobs match these filters", "Clear a filter to see the other jobs in this tab."] : EMPTY[S.tab];
      list.append(h("div", { class: "empty" }, h("b", {}, t), s));
    } else r.jobs.forEach((j) => list.append(card(j)));
    $("count").textContent = r.total + " job(s)" + (r.total > r.jobs.length ? ", showing " + ((r.page - 1) * r.per_page + 1) + "-" + ((r.page - 1) * r.per_page + r.jobs.length) : "");
    $("pager").hidden = r.pages <= 1;
    $("page-info").textContent = "Page " + r.page + " of " + r.pages;
    $("prev").disabled = r.page <= 1;
    $("next").disabled = r.page >= r.pages;
    if (S.tab === "new" && r.jobs.length) loadSummary(); // these New jobs have now been shown
  }

  function renderTabs() {
    const box = $("tabs");
    box.replaceChildren();
    TABS.forEach(([key, label]) => {
      const n = S.summary.counts[key] || 0;
      box.append(h("button", { type: "button", role: "tab", class: "tab", "aria-selected": String(S.tab === key), onclick: () => { S.tab = key; S.page = 1; renderTabs(); loadJobs(); } },
        label, h("span", {}, String(n))));
    });
  }
  function fillFilter(sel, first, values) {
    const keep = sel.value;
    sel.replaceChildren(new Option(first, ""), ...values.map((v) => new Option(v, v)));
    sel.value = values.includes(keep) ? keep : "";
  }
  async function loadSummary() {
    S.summary = await api("GET", "/api/summary");
    renderTabs();
    const f = S.summary.facets;
    fillFilter($("f_company"), "All companies", f.companies);
    fillFilter($("f_role"), "All roles", f.roles);
    fillFilter($("f_country"), "All countries", f.countries);
    const l = S.summary.last_run;
    const p = (l && l.profile) || {};
    $("sub").textContent = l ? "Last search " + new Date(l.finished_at).toLocaleString() + ": " + l.companies + " companies checked, " + l.new_jobs + " new job(s)." + (p.countries && p.countries.length ? " Countries: " + p.countries.join(", ") + "." : "")
      : "No search yet. Choose your roles and countries on the left, then press Run search.";
    const broken = l ? l.broken : [];
    $("health").hidden = !l || !broken.length;
    if (l && broken.length) {
      $("health-title").textContent = broken.length + " company search(es) could not be checked (these are not empty results)";
      $("health-list").replaceChildren(...broken.map((b) => h("div", {}, b.company + " (" + b.role + "): " + (b.reason || "unknown reason"))));
    }
    const hours = l ? (Date.now() - new Date(l.finished_at).getTime()) / 3600000 : 0;
    if (l && hours > 24) banner("Your last search was " + Math.round(hours) + " hours ago. Jobs go stale in about 3 days: press Run search.");
  }
  async function refreshAll() {
    await loadSummary();
    await loadJobs();
  }

  // ---- start ----
  async function init() {
    try {
      const [me, meta] = await Promise.all([api("GET", "/api/me"), api("GET", "/api/meta")]);
      S.me = me.user; S.csrf = me.csrf; S.meta = meta; S.profile = me.profile;
    } catch (e) { return; }
    draft = JSON.parse(JSON.stringify(S.profile));
    if (!draft.companies.length) draft.companies = S.meta.companies.slice();   // never chosen yet: start with all ticked
    paintUser();
    paintDraft();
    await loadSummary();
    if (!S.summary.counts.all) S.tab = "all";
    renderTabs();
    await loadJobs();
    poll();
  }

  // ---- events ----
  $("run").onclick = runSearch;
  $("save").onclick = saveSettings;
  $("add-role").onclick = addCustomRole;
  $("custom-role").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addCustomRole(); } });
  $("country-q").addEventListener("input", (e) => { S.countryQ = e.target.value; renderCountries(); });
  $("company-q").addEventListener("input", (e) => { S.companyQ = e.target.value; renderCompanies(); });
  const shownCompanies = () => S.meta.companies.filter((c) => !S.companyQ.trim() || c.toLowerCase().includes(S.companyQ.trim().toLowerCase()));
  $("company-all").onclick = () => { draft.companies = [...new Set(draft.companies.concat(shownCompanies()))]; renderCompanies(); };
  $("company-none").onclick = () => { const gone = new Set(shownCompanies()); draft.companies = draft.companies.filter((c) => !gone.has(c)); renderCompanies(); };
  $("s_year").addEventListener("change", () => { $("s_unspec_label").hidden = $("s_year").value === ""; });
  let timer = null;
  const reload = () => { S.page = 1; loadJobs(); };
  $("q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(reload, 250); });
  ["f_company", "f_role", "f_country", "f_type", "f_exp", "f_match", "f_batch", "f_sort"].forEach((id) => $(id).addEventListener("change", reload));
  $("prev").onclick = () => { if (S.page > 1) { S.page--; loadJobs(); window.scrollTo({ top: 0 }); } };
  $("next").onclick = () => { if (S.page < S.pages) { S.page++; loadJobs(); window.scrollTo({ top: 0 }); } };
  $("logout").onclick = async () => { try { await api("POST", "/api/auth/logout", {}); } finally { location.replace("/login"); } };
  $("rename").onclick = () => { $("name-edit").hidden = !$("name-edit").hidden; $("name-input").value = S.me.name; $("name-input").focus(); };
  $("name-save").onclick = async () => {
    try {
      const keep = Object.assign({}, S.profile);
      if (!keep.companies.length) delete keep.companies;   // never chosen yet: leave it unset
      const r = await api("PUT", "/api/profile", { settings: keep, name: $("name-input").value });
      S.me.name = r.name; paintUser(); $("name-edit").hidden = true; toast("Name saved");
    } catch (e) { say(e.message, true); }
  };
  $("toggle-setup").onclick = () => {
    const box = $("setup");
    const collapsed = box.classList.toggle("collapsed");
    $("toggle-setup").setAttribute("aria-expanded", String(!collapsed));
    $("toggle-setup").textContent = collapsed ? "Show search settings" : "Hide search settings";
  };
  if (window.matchMedia("(max-width: 980px)").matches) { $("setup").classList.add("collapsed"); $("toggle-setup").setAttribute("aria-expanded", "false"); $("toggle-setup").textContent = "Show search settings"; }

  init();
})();
