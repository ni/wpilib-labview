// A VI review's viewer page (scripts/vi_review.py) shows lvkit's page for one VI in a sandboxed frame.
// lvkit's page holds text from the pull request's VIs, so it runs only in the frame's own origin (the
// sandbox has no allow-same-origin), where it can't reach this site, and tells this page only which change
// is selected. This page never makes it into an HTML blob or URL of this origin, which would run unsandboxed
// if opened in a tab: a loader in the frame makes the blob, in the frame's origin, and goes to it.
"use strict";

const LOADER = `<!DOCTYPE html><meta charset="utf-8"><script>
"use strict";
let loaded = false;
addEventListener("message", (event) => {
  if (loaded || event.source !== parent || !event.data || typeof event.data.lvkitPage !== "string") return;
  loaded = true;
  const url = URL.createObjectURL(new Blob([event.data.lvkitPage], { type: "text/html" }));
  location.replace(url + event.data.hash);
});
parent.postMessage({ lvkitReady: true }, "*");
<\/script>`;

(async () => {
  const frame = document.getElementById("viewer");
  const status = document.getElementById("status");
  const copy = document.getElementById("copy");
  const download = document.getElementById("download");
  let change = Number(new URLSearchParams(location.hash.slice(1)).get("c")) || 0;
  let page = null;

  const label = () => {
    copy.textContent = change ? `Copy link to change ${change}` : "Copy link";
  };
  label();

  window.addEventListener("message", (event) => {
    if (event.source !== frame.contentWindow || !event.data) return;
    if (event.data.lvkitReady && page !== null) {
      frame.contentWindow.postMessage({ lvkitPage: page, hash: location.hash }, "*");
      page = null; // sent once: lvkit's page can't ask for it again
      return;
    }
    const n = event.data.lvkitChange;
    if (!Number.isInteger(n) || n < 0 || n > 1000000 || n === change) return;
    change = n;
    history.replaceState(null, "", n ? `#c=${n}` : location.pathname + location.search);
    label();
  });

  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(location.href);
      copy.textContent = "Copied";
      setTimeout(label, 1500);
    } catch {
      window.prompt("Copy this link", location.href);
    }
  });

  try {
    const response = await fetch(document.body.dataset.view);
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    let blob = await response.blob();
    // The view is stored gzipped; a server may have unzipped it already
    const magic = new Uint8Array(await blob.slice(0, 2).arrayBuffer());
    if (magic[0] === 0x1f && magic[1] === 0x8b) {
      blob = await new Response(blob.stream().pipeThrough(new DecompressionStream("gzip"))).blob();
    }
    page = await blob.text();
    // A download, never a page, even opened in a tab
    download.href = URL.createObjectURL(new Blob([page], { type: "application/octet-stream" }));
    download.hidden = false;
    frame.srcdoc = LOADER;
    status.hidden = true;
  } catch (e) {
    status.textContent = `Couldn't load the view: ${e.message}`;
  }
})();
