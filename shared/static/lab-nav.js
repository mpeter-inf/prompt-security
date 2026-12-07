// Shared navigation for the module UIs: a button back to the lab portal (demo.<domain>).
// Served as a static file (CSP script-src 'self'); the portal address is derived from the current host name,
// e.g. chat.worklabs-acme.de → https://demo.worklabs-acme.de/
(() => {
  const bar = document.querySelector(".topbar");
  if (!bar) return;
  const labels = location.hostname.split(".");
  const isIp = /^[\d.]+$/.test(location.hostname) || location.hostname.includes(":");
  const portal = labels.length > 2 && !isIp ? `${location.protocol}//demo.${labels.slice(1).join(".")}/` : "/";
  const a = document.createElement("a");
  a.className = "button lab-home";
  a.href = portal;
  a.textContent = "← Lab portal";
  a.title = "Back to the start page of the AI Security Demo Lab";
  bar.prepend(a);
  if (portal !== "/") {   // sign out of all lab UIs (session cookie of the lab domain)
    const out = document.createElement("a");
    out.className = "button lab-home";
    out.href = `${portal}logout`;
    out.textContent = "Sign out";
    bar.append(out);
  }
})();
