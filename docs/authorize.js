/* One-time device authorization. Separate page, own script, strict CSP: it never renders review content.
   Verifies the token against GitHub (who it is, and that it can reach the approval workflow) before saving it. */
(function () {
  "use strict";
  const DEVICE_KEY = "yasgu.device";
  const OWNERS = ["Majenayu", "Majenayush"]; // convenience check only; the workflows enforce the owner accounts
  const $ = (id) => document.getElementById(id);
  const m = /^([^.]+)\.github\.io$/.exec(location.hostname), seg = location.pathname.split("/")[1];
  const repo = m && seg && !seg.includes(".") ? m[1] + "/" + seg : "Majenayu/YASGU";
  const say = (t) => { $("msg").textContent = t; };

  async function api(path, token) {
    return fetch("https://api.github.com" + path, { cache: "no-store", headers: { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", Authorization: "Bearer " + token } });
  }

  async function authorize() {
    const token = $("tok").value.trim();
    if (!token) { say("Paste the token first."); return; }
    $("go").disabled = true; say("Checking with GitHub…");
    try {
      const u = await api("/user", token);
      if (!u.ok) throw new Error("GitHub did not accept that token.");
      const login = (await u.json()).login;
      if (!OWNERS.includes(login)) throw new Error(`${login} is not an approved owner account.`);
      const w = await api(`/repos/${repo}/actions/workflows/director-review.yml`, token);
      if (!w.ok) throw new Error("The token cannot reach this repository's workflows. Choose the YASGU repository and Actions: Read and write.");
      const v = await api(`/repos/${repo}/actions/variables?per_page=1`, token);
      localStorage.setItem(DEVICE_KEY, JSON.stringify({ token, login, saved: new Date().toISOString() }));
      $("tok").value = "";
      if (!v.ok) { say("Authorized as " + login + " for decisions. Previews will not play here until the access also has Variables: read."); setTimeout(() => { location.href = "./"; }, 2500); return; }
      say("Authorized as " + login + ". Going back…");
      setTimeout(() => { location.href = "./"; }, 600);
    } catch (e) {
      say(e.message || "Could not check the token.");
      $("go").disabled = false;
    }
  }

  function forget() { localStorage.removeItem(DEVICE_KEY); say("This device was removed. Decisions can no longer be sent from it."); }

  $("go").addEventListener("click", authorize);
  $("tok").addEventListener("keydown", (e) => { if (e.key === "Enter") authorize(); });
  $("forget").addEventListener("click", (e) => { e.preventDefault(); forget(); });
  if (location.hash === "#forget") forget();
  else if (localStorage.getItem(DEVICE_KEY)) say("This device is already authorized. Paste a new token only to replace it.");
})();
