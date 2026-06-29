// Google search reader: capture the query, the shown results, and clicks.

(function () {
  const LA = window.LA;
  if (!LA || LA.isSensitivePage()) return;

  const query = new URL(location.href).searchParams.get("q") || "";
  if (!query) return;

  const clicked = new Set();

  document.addEventListener(
    "click",
    (e) => {
      const a = e.target.closest && e.target.closest("#search a, #rso a");
      if (a && a.href && !a.href.includes("google.")) clicked.add(a.href);
    },
    true
  );

  function shownResults() {
    return Array.from(document.querySelectorAll("#search a, #rso a"))
      .map((a) => a.href)
      .filter((h) => h && !h.includes("google."))
      .slice(0, 20);
  }

  LA.onLeave(() => {
    const client_id = LA.hash("search|" + query + "|" + [...clicked].join(","));
    LA.send({
      type: "search",
      url: location.href,
      title: query,
      client_id,
      captured_at: new Date().toISOString(),
      payload: {
        query,
        clicked: [...clicked],
        shown: shownResults(),
      },
    });
  });
})();
