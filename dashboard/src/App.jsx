import React, { useEffect, useState, useCallback, useRef } from "react";

const api = (path, opts) =>
  fetch(`/api${path}`, opts).then((r) => {
    if (!r.ok) throw new Error(`${path} -> ${r.status}`);
    return r.json();
  });
const post = (path, body) =>
  api(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

const NAV = [
  { id: "overview", label: "Overview", ico: "◎" },
  { id: "review", label: "Flashcards", ico: "🃏" },
  { id: "knowledge", label: "Knowledge", ico: "✦" },
  { id: "notes", label: "Study notes", ico: "▤" },
  { id: "deepdives", label: "Deep dives", ico: "⌘" },
];

function MasteryBar({ value }) {
  const pct = Math.round((value || 0) * 100);
  const color = pct >= 70 ? "var(--ok)" : pct >= 40 ? "var(--warn)" : "var(--down)";
  return (
    <div className="mbar">
      <div className="mbar-fill" style={{ width: `${Math.max(pct, 3)}%`, background: color }} />
      <span className="mbar-label">{pct}%</span>
    </div>
  );
}

export default function App() {
  const [view, setView] = useState("overview");
  const [health, setHealth] = useState(null);
  const [stats, setStats] = useState(null);
  const [topics, setTopics] = useState([]);
  const [focus, setFocus] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [error, setError] = useState(null);

  const refresh = useCallback(async () => {
    try {
      const [h, st, tp, fc, dc] = await Promise.all([
        api("/health"), api("/stats"), api("/topics"), api("/focus"), api("/documents"),
      ]);
      setHealth(h); setStats(st); setTopics(tp); setFocus(fc); setDocuments(dc); setError(null);
    } catch (e) { setError(e.message); }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 10000);
    return () => clearInterval(t);
  }, [refresh]);

  const online = health && health.status === "ok";
  const crumb = {
    overview: "Your learning at a glance",
    review: "Flip through your concepts",
    knowledge: "Concepts you've captured",
    notes: "Detailed LLM study notes",
    deepdives: "Advance mastered topics",
  }[view];

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-logo">L</div>
          <div>
            <div className="brand-name">Learning Assistant</div>
            <div className="brand-sub">local · private</div>
          </div>
        </div>
        <nav className="nav">
          {NAV.map((n) => (
            <button key={n.id} className={`nav-item ${view === n.id ? "active" : ""}`} onClick={() => setView(n.id)}>
              <span className="ico">{n.ico}</span>{n.label}
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <span className={`dot ${online ? "ok" : "down"}`} />
          {online ? "Backend online" : "Backend offline"} · {health?.llm?.provider || "—"}
        </div>
      </aside>

      <main className="main">
        <header className="header">
          <div>
            <h1>{NAV.find((n) => n.id === view)?.label}</h1>
            <div className="crumb">{crumb}</div>
          </div>
          <GlobalSearch onJump={() => setView("knowledge")} />
        </header>

        {error && <div className="banner" style={{ borderLeftColor: "var(--down)" }}>Backend unreachable: {error}</div>}

        {view === "overview" && <Overview stats={stats} focus={focus} topics={topics} documents={documents} health={health} go={setView} />}
        {view === "review" && <Flashcards topics={topics} onChange={refresh} />}
        {view === "knowledge" && <Knowledge topics={topics} />}
        {view === "notes" && <Notes documents={documents} />}
        {view === "deepdives" && <DeepDives focus={focus} onChange={refresh} />}
      </main>
    </div>
  );
}

/* ---------- Global search ---------- */
function GlobalSearch({ onJump }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState(null);
  const [open, setOpen] = useState(false);
  const timer = useRef(null);

  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    if (!q.trim()) { setRes(null); return; }
    timer.current = setTimeout(async () => {
      try { setRes(await api(`/search?q=${encodeURIComponent(q)}&limit=8`)); setOpen(true); }
      catch { setRes(null); }
    }, 250);
  }, [q]);

  return (
    <div className="search" onBlur={() => setTimeout(() => setOpen(false), 150)}>
      <span className="si">⌕</span>
      <input
        value={q}
        placeholder="Search your knowledge…"
        onChange={(e) => setQ(e.target.value)}
        onFocus={() => res && setOpen(true)}
      />
      {open && res && (
        <div className="search-pop">
          <div className="head">{res.results.length} match{res.results.length !== 1 ? "es" : ""} · {res.mode} search</div>
          {res.results.length === 0 && <div className="sr"><div className="e">No matches.</div></div>}
          {res.results.map((r) => (
            <div className="sr" key={r.id}>
              <div className="c">{r.concept}{r.score != null && <span className="faint" style={{ fontWeight: 400 }}> · {Math.round(r.score * 100)}%</span>}</div>
              <div className="e">{r.explanation}</div>
              <div className="s">from {r.source}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/* ---------- Overview (graphical) ---------- */
function Overview({ stats, focus, topics, documents, go }) {
  const tlist = topics || [];
  const withCards = tlist.filter((t) => t.concepts > 0);
  const avgMastery = withCards.length
    ? withCards.reduce((a, t) => a + (t.mastery || 0), 0) / withCards.length
    : 0;

  // Mastery distribution bands
  const bands = { weak: 0, learning: 0, strong: 0 };
  withCards.forEach((t) => {
    if (t.mastery >= 0.7) bands.strong++;
    else if (t.mastery >= 0.4) bands.learning++;
    else bands.weak++;
  });
  const donutSegs = [
    { label: "Strong", value: bands.strong, color: "var(--ok)" },
    { label: "Learning", value: bands.learning, color: "var(--warn)" },
    { label: "Needs work", value: bands.weak, color: "var(--down)" },
  ];

  // Reading activity over last 14 days
  const days = 14;
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const buckets = Array.from({ length: days }, (_, i) => {
    const d = new Date(today); d.setDate(d.getDate() - (days - 1 - i));
    return { d, count: 0 };
  });
  (documents || []).forEach((doc) => {
    if (!doc.created_at) return;
    const dt = new Date(doc.created_at); dt.setHours(0, 0, 0, 0);
    const idx = buckets.findIndex((b) => b.d.getTime() === dt.getTime());
    if (idx >= 0) buckets[idx].count++;
  });

  const topByConcepts = [...withCards].sort((a, b) => b.concepts - a.concepts).slice(0, 6);
  const hour = new Date().getHours();
  const greet = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";

  return (
    <>
      {/* Hero */}
      <div className="hero">
        <div className="hero-text">
          <div className="hero-greet">{greet} 👋</div>
          <div className="hero-sub">
            You've learned <b>{stats?.knowledge_items ?? 0}</b> concepts across{" "}
            <b>{stats?.topics ?? 0}</b> topics from <b>{stats?.documents ?? 0}</b> sources.
          </div>
          <div className="hero-actions">
            <button onClick={() => go("review")}>Study flashcards</button>
            <button className="ghost" onClick={() => go("knowledge")}>Browse knowledge</button>
          </div>
        </div>
        <Ring value={avgMastery} label="avg mastery" sub={`${withCards.length} topics`} />
      </div>

      {/* Metric tiles */}
      <div className="tiles">
        <Tile k="Concepts" v={stats?.knowledge_items} ico="✦" accent />
        <Tile k="Topics" v={stats?.topics} ico="◴" />
        <Tile k="Sources read" v={stats?.documents} ico="▤" />
        <Tile k="Flashcards" v={stats?.cards} ico="🃏" />
      </div>

      <RelevanceFilter filtered={stats?.filtered} />

      {/* Two-up: distribution + activity */}
      <div className="grid-2">
        <div className="panel">
          <h2>Mastery distribution</h2>
          <div className="donut-row">
            <Donut segments={donutSegs} total={withCards.length} />
            <div className="legend">
              {donutSegs.map((s) => (
                <div className="legend-item" key={s.label}>
                  <span className="ldot" style={{ background: s.color }} />
                  <span className="ll">{s.label}</span>
                  <span className="lv">{s.value}</span>
                </div>
              ))}
            </div>
          </div>
        </div>

        <div className="panel">
          <div className="section-title"><h2>Reading activity <span className="muted">· last 14 days</span></h2></div>
          <ActivityChart buckets={buckets} />
        </div>
      </div>

      {/* Top topics by concepts */}
      <div className="panel">
        <h2>Top topics <span className="muted">· by concepts learned</span></h2>
        <div className="barlist">
          {topByConcepts.length === 0 && <div className="empty">Browse with the extension to start learning.</div>}
          {topByConcepts.map((t) => {
            const max = topByConcepts[0].concepts || 1;
            return (
              <div className="barrow" key={t.id}>
                <div className="barlabel">{t.name}</div>
                <div className="bartrack"><div className="barfill" style={{ width: `${(t.concepts / max) * 100}%` }} /></div>
                <div className="barval">{t.concepts}</div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Weak areas */}
      <div className="panel">
        <div className="section-title">
          <h2>Focus next <span className="muted">· weakest topics</span></h2>
          <button className="small" onClick={() => go("review")}>Study flashcards</button>
        </div>
        <table>
          <thead><tr><th>Topic</th><th style={{ width: 170 }}>Mastery</th><th>Concepts</th></tr></thead>
          <tbody>
            {(!focus || focus.length === 0) && <tr><td colSpan={3} className="empty">Nothing yet.</td></tr>}
            {(focus || []).slice(0, 5).map((f) => (
              <tr key={f.id}>
                <td>{f.name}</td>
                <td><MasteryBar value={f.mastery} /></td>
                <td>{f.cards}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
function RelevanceFilter({ filtered }) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const run = async () => {
    setBusy(true); setDone(false);
    try { await post("/reclassify", {}); setDone(true); } finally { setBusy(false); }
  };
  return (
    <div className="banner">
      <span style={{ fontSize: 16 }}>🛡</span>
      <span>
        <b>Relevance filter active.</b> Only genuine learning material becomes knowledge —
        {" "}<b>{filtered ?? 0}</b> noise item{filtered === 1 ? "" : "s"} filtered out (shopping, places, social, logistics).
        {done && <span className="muted"> · cleaning up (filter, dedupe, re-cluster topics)…</span>}
      </span>
      <button className="ghost small" style={{ marginLeft: "auto" }} disabled={busy} onClick={run}>
        {busy ? "Starting…" : "Clean up & re-cluster"}
      </button>
    </div>
  );
}
function Tile({ k, v, warn, accent, ico }) {
  return (
    <div className="tile">
      <div className="tile-top"><span className="k">{k}</span>{ico && <span className="tile-ico">{ico}</span>}</div>
      <div className={`v ${warn ? "warn" : accent ? "accent" : ""}`}>{v ?? "—"}</div>
    </div>
  );
}

/* ---------- SVG charts ---------- */
function Ring({ value, label, sub, size = 116 }) {
  const pct = Math.round((value || 0) * 100);
  const r = (size - 14) / 2;
  const c = 2 * Math.PI * r;
  const off = c * (1 - (value || 0));
  const color = pct >= 70 ? "var(--ok)" : pct >= 40 ? "var(--warn)" : "var(--accent-2)";
  return (
    <div className="ring">
      <svg width={size} height={size}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--bg)" strokeWidth="11" />
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth="11"
          strokeLinecap="round" strokeDasharray={c} strokeDashoffset={off}
          transform={`rotate(-90 ${size / 2} ${size / 2})`} style={{ transition: "stroke-dashoffset .6s ease" }} />
        <text x="50%" y="48%" textAnchor="middle" className="ring-pct">{pct}%</text>
        <text x="50%" y="64%" textAnchor="middle" className="ring-lab">{label}</text>
      </svg>
      {sub && <div className="ring-sub">{sub}</div>}
    </div>
  );
}

function Donut({ segments, total, size = 132 }) {
  const sum = segments.reduce((a, s) => a + s.value, 0) || 1;
  const r = (size - 18) / 2;
  const c = 2 * Math.PI * r;
  let acc = 0;
  return (
    <div className="donut">
      <svg width={size} height={size}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--bg)" strokeWidth="14" />
        {segments.map((s, i) => {
          if (s.value === 0) return null;
          const frac = s.value / sum;
          const dash = `${frac * c} ${c}`;
          const off = -acc * c;
          acc += frac;
          return (
            <circle key={i} cx={size / 2} cy={size / 2} r={r} fill="none" stroke={s.color} strokeWidth="14"
              strokeDasharray={dash} strokeDashoffset={off}
              transform={`rotate(-90 ${size / 2} ${size / 2})`} style={{ transition: "stroke-dasharray .6s" }} />
          );
        })}
        <text x="50%" y="47%" textAnchor="middle" className="ring-pct">{total}</text>
        <text x="50%" y="63%" textAnchor="middle" className="ring-lab">topics</text>
      </svg>
    </div>
  );
}

function ActivityChart({ buckets }) {
  const max = Math.max(1, ...buckets.map((b) => b.count));
  return (
    <div className="activity">
      {buckets.map((b, i) => (
        <div className="abar-wrap" key={i} title={`${b.d.toLocaleDateString()} · ${b.count} sources`}>
          <div className="abar" style={{ height: `${(b.count / max) * 100}%`, opacity: b.count ? 1 : 0.25 }} />
          <div className="alabel">{b.d.getDate()}</div>
        </div>
      ))}
    </div>
  );
}

/* ---------- Review (with topic picker) ---------- */
function Flashcards({ topics, onChange }) {
  const [cards, setCards] = useState([]);
  const [idx, setIdx] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [picked, setPicked] = useState(null);
  const [loading, setLoading] = useState(false);

  const withCards = topics.filter((t) => t.concepts > 0);

  const start = async (slug) => {
    setLoading(true);
    setPicked(slug);
    try {
      const qs = slug ? `?topic=${encodeURIComponent(slug)}` : "";
      const data = await api(`/flashcards${qs}`);
      setCards(data); setIdx(0); setFlipped(false);
    } finally { setLoading(false); }
  };

  const exit = () => { setCards([]); setIdx(0); setFlipped(false); };
  const go = (delta) => { setFlipped(false); setIdx((i) => Math.min(Math.max(i + delta, 0), cards.length - 1)); };

  // "Got it" / "Again" lightly feed spaced repetition (no typing, no grading).
  const mark = async (rating) => {
    const c = cards[idx];
    if (c) { try { await post("/review/answer", { card_id: c.id, rating }); onChange(); } catch { /* ignore */ } }
    if (idx + 1 < cards.length) go(1); else exit();
  };

  useEffect(() => {
    if (cards.length === 0) return;
    const onKey = (e) => {
      if (e.key === " ") { e.preventDefault(); setFlipped((f) => !f); }
      else if (e.key === "ArrowRight") go(1);
      else if (e.key === "ArrowLeft") go(-1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cards, idx]);

  if (cards.length > 0) {
    const c = cards[idx];
    const pct = Math.round(((idx + 1) / cards.length) * 100);
    return (
      <div className="panel">
        <div className="section-title">
          <h2 style={{ margin: 0 }}>Flashcards {picked ? `· ${topics.find((t) => t.slug === picked)?.name || ""}` : "· all topics"}</h2>
          <button className="ghost small" onClick={exit}>Done</button>
        </div>
        <div className="progress"><div style={{ width: `${pct}%` }} /></div>
        <div className="fc-meta">
          <span>Card {idx + 1} of {cards.length}</span>
          {c.topic && <span className="pill ok">{c.topic}</span>}
          {c.level === "advanced" && <span className="pill lvl">advanced</span>}
          <span className="faint" style={{ marginLeft: "auto" }}>Space = flip · ← → = navigate</span>
        </div>

        <div className={`flashcard ${flipped ? "flipped" : ""}`} onClick={() => setFlipped((f) => !f)}>
          <div className="fc-inner">
            <div className="fc-face fc-front">
              <span className="fc-tag">CONCEPT</span>
              <div className="fc-text">{c.front}</div>
              <span className="fc-hint">click to reveal</span>
            </div>
            <div className="fc-face fc-back">
              <span className="fc-tag">EXPLANATION</span>
              <div className="fc-text back">{c.back}</div>
            </div>
          </div>
        </div>

        <div className="fc-controls">
          <button className="ghost" onClick={() => go(-1)} disabled={idx === 0}>← Prev</button>
          {flipped ? (
            <div className="row" style={{ gap: 8 }}>
              <button className="ghost" onClick={() => mark(1)}>Again</button>
              <button onClick={() => mark(4)}>Got it ✓</button>
            </div>
          ) : (
            <button onClick={() => setFlipped(true)}>Flip</button>
          )}
          <button className="ghost" onClick={() => go(1)} disabled={idx + 1 >= cards.length}>Next →</button>
        </div>
      </div>
    );
  }

  return (
    <div className="panel">
      <h2>Flashcards by topic</h2>
      <p className="muted" style={{ marginTop: -6 }}>Pick a topic to flip through its most important concepts. Front shows the concept, flip to see the explanation.</p>
      <div className="chips">
        <button className="chip" onClick={() => start(null)}>All topics</button>
        {withCards.map((t) => (
          <button key={t.id} className={`chip ${picked === t.slug ? "on" : ""}`} onClick={() => start(t.slug)}>
            {t.name} <span className="ct">{t.concepts}</span>
          </button>
        ))}
      </div>
      {loading && <div className="empty">Loading…</div>}
      {withCards.length === 0 && <div className="empty">No topics with concepts yet.</div>}
    </div>
  );
}

/* ---------- Knowledge ---------- */
function Knowledge({ topics }) {
  const [active, setActive] = useState(null);
  const [items, setItems] = useState([]);
  useEffect(() => {
    const q = active ? `?topic=${encodeURIComponent(active)}` : "";
    api(`/knowledge${q}`).then(setItems).catch(() => setItems([]));
  }, [active]);
  return (
    <div className="panel">
      <h2>What you've learned <span className="muted">· {items.length} concepts</span></h2>
      <div className="chips" style={{ marginBottom: 14 }}>
        <button className={`chip ${!active ? "on" : ""}`} onClick={() => setActive(null)}>All</button>
        {topics.filter((t) => t.concepts > 0).map((t) => (
          <button key={t.id} className={`chip ${active === t.slug ? "on" : ""}`} onClick={() => setActive(t.slug)}>
            {t.name} <span className="ct">{t.concepts}</span>
          </button>
        ))}
      </div>
      <table>
        <thead><tr><th>Concept</th><th>What you learned</th><th>Source</th></tr></thead>
        <tbody>
          {items.length === 0 && <tr><td colSpan={3} className="empty">Nothing here yet.</td></tr>}
          {items.map((k) => (
            <tr key={k.id}><td style={{ fontWeight: 600 }}>{k.concept}</td><td>{k.explanation}</td><td className="mono">{k.source}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------- Study notes ---------- */
const SOURCE_ICON = { article: "📄", llm_chat: "💬", search: "🔎", deepdive: "⌘" };

function Notes({ documents }) {
  const [open, setOpen] = useState(null);
  const [loadingId, setLoadingId] = useState(null);
  const [query, setQuery] = useState("");

  const show = async (id) => {
    setLoadingId(id);
    try { setOpen(await api(`/documents/${id}`)); }
    catch { /* ignore */ }
    finally { setLoadingId(null); }
  };

  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") setOpen(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const q = query.trim().toLowerCase();
  const docs = q
    ? documents.filter((d) =>
        (d.title || "").toLowerCase().includes(q) ||
        (d.summary || "").toLowerCase().includes(q) ||
        (d.topics || []).join(" ").toLowerCase().includes(q))
    : documents;

  return (
    <>
      <div className="section-title">
        <h2 style={{ margin: 0 }}>Study notes <span className="muted">· {documents.length} sources</span></h2>
        <input className="mini-search" placeholder="Filter notes…" value={query} onChange={(e) => setQuery(e.target.value)} />
      </div>

      {docs.length === 0 && <div className="panel"><div className="empty">No sources{q ? " match your filter" : " yet"}.</div></div>}

      <div className="note-grid">
        {docs.map((d) => (
          <button className="note-card" key={d.id} onClick={() => show(d.id)}>
            <div className="note-card-head">
              <span className="src-ico">{SOURCE_ICON[d.type] || "•"}</span>
              {d.difficulty && <span className="pill lvl">{d.difficulty}</span>}
              {d.has_note && <span className="note-dot" title="Detailed note available" />}
            </div>
            <h3 className="note-card-title">{d.title || d.url}</h3>
            {d.summary && <p className="note-card-sum">{d.summary}</p>}
            <div className="note-card-foot">
              {(d.topics || []).slice(0, 3).map((t, i) => <span className="tagchip" key={i}>{t}</span>)}
              {(d.topics || []).length > 3 && <span className="tagchip more">+{d.topics.length - 3}</span>}
            </div>
            {loadingId === d.id && <div className="note-card-loading">Opening…</div>}
          </button>
        ))}
      </div>

      {open && (
        <div className="drawer-overlay" onClick={() => setOpen(null)}>
          <article className="drawer" onClick={(e) => e.stopPropagation()}>
            <button className="drawer-close" onClick={() => setOpen(null)} aria-label="Close">×</button>
            <div className="drawer-kicker">
              <span className="src-ico">{SOURCE_ICON[open.type] || "•"}</span>
              {open.difficulty && <span className="pill lvl">{open.difficulty}</span>}
            </div>
            <h1 className="drawer-title">{open.title}</h1>
            {open.url && <a className="drawer-src" href={open.url} target="_blank" rel="noreferrer">{open.url} ↗</a>}

            {!open.note ? (
              <p className="muted" style={{ marginTop: 20 }}>No detailed note for this source.</p>
            ) : (
              <div className="reading">
                {open.note.detailed_summary && (
                  <section><h4>Summary</h4><p>{open.note.detailed_summary}</p></section>
                )}
                {open.note.key_points?.length > 0 && (
                  <section><h4>🔑 Key details</h4><ul>{open.note.key_points.map((x, i) => <li key={i}>{x}</li>)}</ul></section>
                )}
                {open.note.caveats?.length > 0 && (
                  <section className="sec-warn"><h4>⚠ Caveats</h4><ul>{open.note.caveats.map((x, i) => <li key={i}>{x}</li>)}</ul></section>
                )}
                {open.note.tradeoffs?.length > 0 && (
                  <section className="sec-trade"><h4>⚖ Tradeoffs</h4><ul>{open.note.tradeoffs.map((x, i) => <li key={i}>{x}</li>)}</ul></section>
                )}
              </div>
            )}

            {open.concepts?.length > 0 && (
              <section className="reading">
                <h4>Concepts ({open.concepts.length})</h4>
                <div className="concept-list">
                  {open.concepts.map((c, i) => (
                    <div className="concept" key={i}><b>{c.concept}</b><span>{c.explanation}</span></div>
                  ))}
                </div>
              </section>
            )}
          </article>
        </div>
      )}
    </>
  );
}

/* ---------- Deep dives ---------- */
function DeepDives({ focus, onChange }) {
  const [busy, setBusy] = useState(null);
  const [result, setResult] = useState(null);
  const deepen = async (id, name) => {
    setBusy(`d${id}`); setResult(null);
    try {
      const r = await post("/deepdive/start", { topic_id: id });
      setResult({ name, added: r.added ?? 0 });
      await onChange();
    } finally { setBusy(null); }
  };
  return (
    <>
      {result && (
        <div className="banner">
          ✦ Added <b>&nbsp;{result.added} advanced flashcards&nbsp;</b> for <b>&nbsp;{result.name}</b>. Study them in Flashcards.
        </div>
      )}
      <div className="panel">
        <h2>Go deeper <span className="muted">· research & add advanced flashcards for any topic</span></h2>
        <p className="muted" style={{ marginTop: -6 }}>The research agent finds the next-level concepts and adds them directly as advanced flashcards.</p>
        <table>
          <thead><tr><th>Topic</th><th style={{ width: 170 }}>Mastery</th><th>Concepts</th><th></th></tr></thead>
          <tbody>
            {(focus || []).length === 0 && <tr><td colSpan={4} className="empty">No topics yet.</td></tr>}
            {(focus || []).map((f) => (
              <tr key={f.id}>
                <td>{f.name}</td><td><MasteryBar value={f.mastery} /></td><td>{f.cards}</td>
                <td><button className="ghost small" disabled={busy === `d${f.id}`} onClick={() => deepen(f.id, f.name)}>{busy === `d${f.id}` ? "Researching…" : "Go deeper"}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
