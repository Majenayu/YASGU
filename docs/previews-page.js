window.toast = function (msg, kind) {
  const t = document.createElement("div"); t.className = "toast " + (kind || "info"); t.textContent = msg;
  document.getElementById("toasts").appendChild(t); setTimeout(() => t.remove(), 8000);
};
window.mountPreviews(document.getElementById("pv-root"));
