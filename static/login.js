"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  let mode = "login";
  let busy = false;

  // decorative strip of country codes on the left
  const demo = ["IN", "US", "GB", "DE", "SG", "AE", "CA", "RU", "CN", "JP", "NL", "AU", "FR", "IE", "KR", "SE"];
  const hot = new Set(["IN", "RU", "CN", "DE"]);
  demo.forEach((c) => {
    const s = document.createElement("span");
    s.className = "code" + (hot.has(c) ? " hot" : "");
    s.textContent = c;
    $("codes").appendChild(s);
  });

  function setMode(next) {
    mode = next;
    const reg = mode === "register";
    $("tab-login").setAttribute("aria-selected", String(!reg));
    $("tab-register").setAttribute("aria-selected", String(reg));
    $("title").textContent = reg ? "Create your account" : "Sign in";
    $("submit").textContent = reg ? "Create account" : "Sign in";
    $("name-field").hidden = !reg;
    $("hint").hidden = !reg;
    $("password").autocomplete = reg ? "new-password" : "current-password";
    showError("");
  }
  function showError(text) {
    $("error").hidden = !text;
    $("error").textContent = text;
  }
  async function post(url, body) {
    const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    let out = {};
    try { out = await res.json(); } catch (e) { /* not JSON */ }
    if (!res.ok) throw new Error(out.error || "Something went wrong. Try again.");
    return out;
  }
  function setBusy(on) {
    busy = on;
    $("submit").disabled = on;
  }

  $("tab-login").onclick = () => setMode("login");
  $("tab-register").onclick = () => setMode("register");
  $("show").onclick = () => {
    const p = $("password");
    const hide = p.type === "text";
    p.type = hide ? "password" : "text";
    $("show").textContent = hide ? "Show" : "Hide";
  };

  $("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (busy) return;
    const email = $("email").value.trim();
    const password = $("password").value;
    if (!email) { showError("Enter your email address."); $("email").focus(); return; }
    if (!password) { showError("Enter your password."); $("password").focus(); return; }
    if (mode === "register" && !$("name").value.trim()) { showError("Enter your name."); $("name").focus(); return; }
    showError("");
    setBusy(true);
    try {
      await post(mode === "register" ? "/api/auth/register" : "/api/auth/login",
        { email, password, name: $("name").value });
      location.replace("/");
    } catch (err) {
      showError(err.message);
      setBusy(false);
    }
  });

  // Google sign-in: shown only when the server has a GOOGLE_CLIENT_ID
  async function setupGoogle() {
    let cfg;
    try { cfg = await (await fetch("/api/config")).json(); } catch (e) { return; }
    if (!cfg.google_client_id) return;
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.async = true;
    script.onload = () => {
      if (!window.google || !google.accounts) return;
      google.accounts.id.initialize({
        client_id: cfg.google_client_id,
        callback: async (resp) => {
          showError("");
          try {
            await post("/api/auth/google", { credential: resp.credential });
            location.replace("/");
          } catch (err) { showError(err.message); }
        },
      });
      google.accounts.id.renderButton($("google-button"), { theme: "outline", size: "large", text: "continue_with", width: 400, shape: "rectangular" });
      $("google-box").hidden = false;
    };
    document.head.appendChild(script);
  }
  setupGoogle();
})();
