// A VI review's viewer page (scripts/vi_review.py) shows lvkit's pages for one VI in sandboxed frames: a
// diff, or a front panel for each side. lvkit's pages hold text from the pull request's VIs, so each runs only
// in its frame's own origin (the sandbox has no allow-same-origin), where it can't reach this site, and tells
// this page only which change is selected. This page never makes one into an HTML blob or URL of this
// origin, which would run unsandboxed if opened in a tab: a loader in the frame makes the blob, in the
// frame's origin, and goes to it.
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
  const frames = [...document.querySelectorAll("iframe.lvkit")];
  const status = document.getElementById("status");
  const copy = document.getElementById("copy"); // a diff's page only
  const pages = new Map(); // each frame's lvkit page, until it's sent
  let change = Number(new URLSearchParams(location.hash.slice(1)).get("c")) || 0;

  const label = () => {
    if (copy) copy.textContent = change ? `Copy link to change ${change}` : "Copy link";
  };
  label();

  window.addEventListener("message", (event) => {
    const frame = frames.find((f) => f.contentWindow === event.source);
    if (!frame || !event.data) return;
    if (event.data.lvkitReady && pages.has(frame)) {
      frame.contentWindow.postMessage({ lvkitPage: pages.get(frame), hash: location.hash }, "*");
      pages.delete(frame); // sent once: lvkit's page can't ask for it again
      return;
    }
    const n = event.data.lvkitChange;
    if (!copy || !Number.isInteger(n) || n < 0 || n > 1000000 || n === change) return;
    change = n;
    history.replaceState(null, "", n ? `#c=${n}` : location.pathname + location.search);
    label();
  });

  if (copy) {
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(location.href);
        copy.textContent = "Copied";
        setTimeout(label, 1500);
      } catch {
        window.prompt("Copy this link", location.href);
      }
    });
  }

  try {
    await Promise.all(frames.map(async (frame) => {
      const response = await fetch(frame.dataset.view);
      if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
      let blob = await response.blob();
      // The view is stored gzipped; a server may have unzipped it already
      const magic = new Uint8Array(await blob.slice(0, 2).arrayBuffer());
      if (magic[0] === 0x1f && magic[1] === 0x8b) {
        blob = await new Response(blob.stream().pipeThrough(new DecompressionStream("gzip"))).blob();
      }
      const page = await blob.text();
      // A download, never a page, even opened in a tab
      const download = document.getElementById(frame.dataset.download);
      download.href = URL.createObjectURL(new Blob([page], { type: "application/octet-stream" }));
      download.hidden = false;
      pages.set(frame, page);
      frame.srcdoc = LOADER;
    }));
    status.hidden = true;
  } catch (e) {
    status.textContent = `Couldn't load the view: ${e.message}`;
  }
})();
