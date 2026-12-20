/*
 * Landing page (public home).
 * Explains what the product does, then sends people to register or sign in.
 * The hero demo runs entirely in the browser: it measures key timings locally and sends nothing anywhere.
 */
import { useEffect, useRef, useState } from "react";

const median = (a) => {
  if (!a.length) return 0;
  const s = [...a].sort((x, y) => x - y);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

/* Faint placeholder bars shown before the visitor types. */
const GHOST = [38, 22, 46, 30, 54, 26, 42, 34, 58, 24, 40, 50, 28, 44, 32, 52, 36, 48, 26, 56, 30, 42, 38, 50, 24, 46, 34, 54, 28, 40, 48, 32, 44, 36, 52, 30];
const MAX_KEYS = 36;
const MAX_DWELL = 250;
const MAX_GAP = 500;

function RhythmDemo() {
  const [events, setEvents] = useState([]);
  const down = useRef(new Map());
  const lastUp = useRef(null);

  const onKeyDown = (e) => {
    if (e.repeat || down.current.has(e.code)) return;
    const now = performance.now();
    down.current.set(e.code, { t: now, gap: lastUp.current == null ? null : Math.max(0, now - lastUp.current) });
  };
  const onKeyUp = (e) => {
    const d = down.current.get(e.code);
    if (!d) return;
    down.current.delete(e.code);
    const now = performance.now();
    lastUp.current = now;
    setEvents((prev) => [...prev, { dwell: now - d.t, gap: d.gap, t: now }].slice(-MAX_KEYS));
  };
  const clear = () => {
    setEvents([]);
    down.current.clear();
    lastUp.current = null;
  };

  const gaps = events.filter((x) => x.gap != null && x.gap < 2000).map((x) => x.gap);
  const recent = events.slice(-20);
  const span = recent.length > 1 ? recent[recent.length - 1].t - recent[0].t : 0;
  const speed = span > 0 && span < 20000 ? Math.round(((recent.length - 1) / span) * 60000) : 0;
  const stats = [
    { label: "Typical key hold", value: events.length ? `${Math.round(median(events.map((x) => x.dwell)))} ms` : "-" },
    { label: "Typical gap between keys", value: gaps.length ? `${Math.round(median(gaps))} ms` : "-" },
    { label: "Speed", value: speed ? `${speed} keys/min` : "-" },
  ];

  return (
    <div className="lp-demo">
      <div className="lp-demo-head">
        <h2>Try it: see your typing rhythm</h2>
        <p>Type anything below. The bars show how long you hold each key and how long you pause between keys. This runs in your browser only. Nothing is sent or saved.</p>
      </div>
      <input
        className="lp-demo-input"
        type="text"
        placeholder="Type a sentence here…"
        aria-label="Type here to see your typing rhythm"
        autoComplete="off"
        autoCorrect="off"
        autoCapitalize="off"
        spellCheck={false}
        onKeyDown={onKeyDown}
        onKeyUp={onKeyUp}
      />
      <div className={`lp-wave ${events.length ? "filled" : ""}`} role="img" aria-label="Chart of your key hold times and gaps between keys">
        <span className="lp-axis" />
        {Array.from({ length: MAX_KEYS }).map((_, i) => {
          const offset = MAX_KEYS - events.length;
          const ev = i >= offset ? events[i - offset] : null;
          const up = ev ? Math.max(4, (Math.min(ev.dwell, MAX_DWELL) / MAX_DWELL) * 64) : GHOST[i] * 0.55;
          const dn = ev ? (ev.gap == null ? 0 : Math.max(3, (Math.min(ev.gap, MAX_GAP) / MAX_GAP) * 64)) : GHOST[(i + 11) % GHOST.length] * 0.4;
          return (
            <span className={`lp-col ${ev ? "on" : ""}`} key={i}>
              <i className="lp-up" style={{ height: up }} />
              <i className="lp-dn" style={{ height: dn }} />
            </span>
          );
        })}
      </div>
      <div className="lp-legend">
        <span><i className="lp-key up" /> Above the line: how long each key is held</span>
        <span><i className="lp-key dn" /> Below the line: pause before the next key</span>
      </div>
      <dl className="lp-stats">
        {stats.map((s) => (
          <div key={s.label}>
            <dt>{s.label}</dt>
            <dd>{s.value}</dd>
          </div>
        ))}
      </dl>
      <div className="lp-demo-foot">
        <p>{events.length ? "Your rhythm is as personal as a signature. This is what the system learns." : "Most people have a rhythm that stays stable from day to day."}</p>
        <button type="button" className="lp-textbtn" onClick={clear} disabled={!events.length}>Clear</button>
      </div>
    </div>
  );
}

const STEPS = [
  { title: "Sign in as usual", body: "Create an account with a username and a strong password. Passwords are stored as bcrypt hashes." },
  { title: "Build your typing profile", body: "Type the short passage in your workspace. It takes 250 samples, and you can spread them over as many sessions as you like." },
  { title: "Stay protected while you work", body: "Every 30 keystrokes are compared with your profile by two machine-learning models. You do not have to do anything." },
  { title: "Respond when something looks off", body: "If the rhythm stops matching, the system checks more often and, if needed, asks for your password again." },
];

const LEVELS = [
  { name: "Low risk", rule: "Fewer than 3 in 10 recent checks look unusual", action: "Your session continues normally.", cls: "low" },
  { name: "Medium risk", rule: "3 to 6 in 10 recent checks look unusual", action: "The system checks your typing more often.", cls: "med" },
  { name: "High risk", rule: "More than 6 in 10 recent checks look unusual", action: "The session locks, you re-enter your password, and an alert is created.", cls: "high" },
];

const FAQ = [
  { q: "Does it read what I type?", a: "No. It records which key was pressed (as a key code) and when it went down and came back up. The words and sentences you type are not saved." },
  { q: "How long does setup take?", a: "You type a short passage until 250 samples are collected, which is roughly eight repetitions depending on pauses. Progress is saved, so you can stop and carry on in a later session." },
  { q: "What happens if my session gets locked?", a: "A High risk result pauses the session and asks for your password. Enter it and you carry on. Administrators can also lock or end a session." },
  { q: "Do I need to install anything?", a: "No. Everything works in the browser. The desktop agent is optional and only runs with your consent." },
  { q: "Who can see my data?", a: "Administrators can review session risk, alerts, and the stored timing data for monitoring. Your typed text is never part of it." },
];

const MORE = [
  { title: "Hold time", body: "How long each key stays pressed." },
  { title: "Gaps between keys", body: "Timing between pairs and triples of keys." },
  { title: "Typing bursts", body: "How many keys you type before a pause." },
  { title: "Corrections", body: "How you use Backspace and how quickly you fix mistakes." },
];

function RiskSimulator() {
  const [n, setN] = useState(1);
  const ratio = n / 5;
  const cls = ratio > 0.6 ? "high" : ratio >= 0.3 ? "med" : "low";
  const level = LEVELS.find((l) => l.cls === cls);
  return (
    <div className="lp-sim">
      <label htmlFor="sim-range">
        Out of the last 5 checks, how many looked unusual? <strong>{n}</strong>
      </label>
      <input id="sim-range" type="range" min="0" max="5" step="1" value={n} onChange={(e) => setN(Number(e.target.value))} />
      <div className="lp-simbar" aria-hidden="true">
        <i className="z-low" />
        <i className="z-med" />
        <i className="z-high" />
        <span className="lp-simmark" style={{ left: `${ratio * 100}%` }} />
      </div>
      <p className={`lp-simout ${cls}`} aria-live="polite">
        <strong>{level.name}.</strong> {level.action}
      </p>
      <p className="lp-simnote">Simplified: the real system also counts a check as half unusual when only one of its two models flags it.</p>
      <div className="lp-levels">
        {LEVELS.map((l) => (
          <div className={`lp-level ${l.cls}${l.cls === cls ? " active" : ""}`} key={l.name}>
            <h3>{l.name}</h3>
            <p className="lp-rule">{l.rule}</p>
            <p>{l.action}</p>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function Landing({ onLogin, onRegister, apiBase }) {
  /* Wake the backend early: free hosting tiers sleep when idle, so signing in feels instant. */
  useEffect(() => {
    if (!apiBase) return;
    fetch(`${apiBase}/health`, { cache: "no-store" }).catch(() => {});
  }, [apiBase]);

  return (
    <div className="lp">
      <a className="lp-skip" href="#lp-main">Skip to content</a>
      <header className="lp-nav">
        <div className="lp-wrap lp-nav-in">
          <a className="lp-brand" href="#top" aria-label="Continuous Authentication home">
            <span className="logo">KD</span>
            <strong>Continuous Authentication</strong>
          </a>
          <nav className="lp-links" aria-label="Page sections">
            <a href="#how-it-works">How it works</a>
            <a href="#risk">Risk response</a>
            <a href="#privacy">Privacy</a>
            <a href="#who-its-for">Who it is for</a>
            <a href="#faq">FAQ</a>
          </nav>
          <div className="lp-nav-cta">
            <button type="button" className="ghost" onClick={onLogin}>Sign in</button>
            <button type="button" className="primary" onClick={onRegister}>Create account</button>
          </div>
        </div>
      </header>

      <main id="lp-main">
        <section className="lp-hero" id="top">
          <div className="lp-wrap lp-hero-in">
            <div className="lp-hero-copy">
              <h1>Logins check you once. Your typing keeps checking.</h1>
              <p className="lp-lead">
                Continuous Authentication learns how you type, using only the timing between keys and never the words. If someone else takes over your session, it notices and responds.
              </p>
              <div className="lp-cta">
                <button type="button" className="primary lp-big" onClick={onRegister}>Create your account</button>
                <button type="button" className="ghost lp-big" onClick={onLogin}>Sign in</button>
              </div>
              <ul className="lp-proof">
                <li>Never stores what you type</li>
                <li>Works alongside your password</li>
                <li>Responds in steps, not all-or-nothing</li>
              </ul>
            </div>
            <RhythmDemo />
          </div>
        </section>

        <section className="lp-sec lp-problem" aria-labelledby="problem-h">
          <div className="lp-wrap lp-split">
            <h2 id="problem-h">A password only protects the front door</h2>
            <div className="lp-prose">
              <p>Once someone is signed in, most systems stop asking questions. A leaked password, a shared laptop, or a screen left unlocked is enough for a stranger to act as you.</p>
              <p>Typing rhythm fills that gap. It is hard to copy, it needs no extra device, and it runs quietly in the background for as long as the session lasts.</p>
            </div>
          </div>
        </section>

        <section className="lp-sec" id="how-it-works" aria-labelledby="how-h">
          <div className="lp-wrap">
            <h2 id="how-h">How it works</h2>
            <p className="lp-sub">Four steps, and only the first two need anything from you.</p>
            <ol className="lp-steps">
              {STEPS.map((s, i) => (
                <li key={s.title}>
                  <span className="lp-num" aria-hidden="true">{i + 1}</span>
                  <h3>{s.title}</h3>
                  <p>{s.body}</p>
                </li>
              ))}
            </ol>
            <div className="lp-measure">
              <h3>What the system measures</h3>
              <ul>
                {MORE.map((m) => (
                  <li key={m.title}><strong>{m.title}.</strong> {m.body}</li>
                ))}
              </ul>
            </div>
          </div>
        </section>

        <section className="lp-sec lp-risk" id="risk" aria-labelledby="risk-h">
          <div className="lp-wrap lp-risk-grid">
            <div>
              <h2 id="risk-h">The response matches the risk</h2>
              <p className="lp-sub">A single odd keystroke never locks you out. The system looks at your last few checks together before it acts. Move the slider to see how it decides.</p>
            </div>
            <RiskSimulator />
          </div>
        </section>

        <section className="lp-sec" id="privacy" aria-labelledby="priv-h">
          <div className="lp-wrap">
            <h2 id="priv-h">Built to learn your rhythm, not read your words</h2>
            <div className="lp-priv">
              <div>
                <h3>What it records</h3>
                <ul className="lp-list yes">
                  <li>Which key was pressed, as a key code rather than the typed character</li>
                  <li>When each key went down and came back up</li>
                  <li>Timing summaries calculated from those moments</li>
                </ul>
              </div>
              <div>
                <h3>What it never records</h3>
                <ul className="lp-list no">
                  <li>The words or sentences you type, saved as text</li>
                  <li>Your password, or anything typed outside the typing box in the browser</li>
                  <li>Anything from the optional desktop agent unless you consent to it</li>
                </ul>
              </div>
            </div>
            <p className="lp-note">An optional desktop agent can check your rhythm across other apps. It is visible while it runs, needs your consent, and stops whenever you choose.</p>
          </div>
        </section>

        <section className="lp-sec lp-who" id="who-its-for" aria-labelledby="who-h">
          <div className="lp-wrap">
            <h2 id="who-h">One sign-in, the right space for each role</h2>
            <div className="lp-roles">
              <div>
                <h3>Users</h3>
                <ul>
                  <li>Build and track your typing profile</li>
                  <li>See your live risk level and recent checks</li>
                  <li>Re-enter your password if a session is locked</li>
                  <li>Manage your account and change your password</li>
                </ul>
              </div>
              <div>
                <h3>Administrators</h3>
                <ul>
                  <li>See registered users and live sessions</li>
                  <li>Open any session to review its risk history</li>
                  <li>Lock or end a session when needed</li>
                  <li>Review security alerts and export a CSV report</li>
                </ul>
              </div>
            </div>
          </div>
        </section>

        <section className="lp-sec" id="faq" aria-labelledby="faq-h">
          <div className="lp-wrap lp-faq-wrap">
            <h2 id="faq-h">Common questions</h2>
            <div className="lp-faq">
              {FAQ.map((f) => (
                <details key={f.q}>
                  <summary>{f.q}</summary>
                  <p>{f.a}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        <section className="lp-final" aria-labelledby="final-h">
          <div className="lp-wrap lp-final-in">
            <div>
              <h2 id="final-h">Ready to protect your sessions?</h2>
              <p>Create an account, type the short passage, and your profile is ready to guard every session after it.</p>
            </div>
            <div className="lp-cta">
              <button type="button" className="lp-light lp-big" onClick={onRegister}>Create your account</button>
              <button type="button" className="ghost light lp-big" onClick={onLogin}>Sign in</button>
            </div>
          </div>
        </section>
      </main>

      <footer className="lp-foot">
        <div className="lp-wrap lp-foot-in">
          <span><span className="logo">KD</span> Continuous Authentication</span>
          <span>Built with React, FastAPI, scikit-learn and PostgreSQL. Timings only, never your text.</span>
        </div>
      </footer>
    </div>
  );
}
