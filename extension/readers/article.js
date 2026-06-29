// Article/blog reader.
//
// Phase 0 uses a lightweight main-content extraction so the extension works
// without a build step. Phase 1 swaps in Mozilla Readability.js (bundled) for
// clean extraction; the capture/dispatch contract here stays the same.

(function () {
  const LA = window.LA;
  if (!LA || LA.isSensitivePage()) return;

  function extract() {
    const el =
      document.querySelector("article") ||
      document.querySelector("main") ||
      document.body;
    const text = (el.innerText || "").replace(/\s+\n/g, "\n").trim();
    const byline =
      document.querySelector('meta[name="author"]')?.content ||
      document.querySelector('[rel="author"]')?.textContent?.trim() ||
      "";
    return { text, byline };
  }

  function looksLikeArticle(text) {
    return (
      text.length > 1000 ||
      !!document.querySelector("article") ||
      document.querySelector('meta[property="og:type"]')?.content === "article"
    );
  }

  LA.onLeave(() => {
    if (LA.readingSeconds() < (LA.config.minReadingSeconds || 15)) return;
    const { text, byline } = extract();
    if (!text || !looksLikeArticle(text)) return;

    const title = document.title || "";
    const client_id = LA.hash(title + "|" + text.slice(0, 4000));
    LA.send({
      type: "article",
      url: location.href,
      title,
      client_id,
      captured_at: new Date().toISOString(),
      payload: {
        text: text.slice(0, 20000),
        meta: {
          author: byline,
          reading_seconds: LA.readingSeconds(),
          scroll_depth: LA.scrollDepth(),
        },
      },
    });
  });
})();
