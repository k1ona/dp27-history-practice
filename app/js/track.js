// Practice log for the teacher's dashboard. Each event (an item checked, a chunk read, an answer submitted,
// a review card answered, minutes of active use) waits in the sync queue and is sent in batches when the
// student is signed in and online. Answer text is not part of the log (submissions carry it, as before).
import { db } from "./db.js";
import { content } from "./content.js";
import { uuid } from "./util.js";
import { api, syncEnabled } from "./sync.js";

const APP = "dp27-history";
const BATCH = 100;
const MAX_EVENTS = 4000;
let timer = null;
let sending = false;
let sectionIds = null;

/** The section an item, chunk or question ID belongs to (IDs start with their section's ID). */
export async function sectionOf(id) {
  if (!sectionIds) {
    try { sectionIds = (await content.map()).sections.map((s) => s.sectionId).sort((a, b) => b.length - a.length); } catch { sectionIds = []; }
  }
  const text = String(id || "");
  return sectionIds.find((s) => text === s || text.startsWith(`${s}-`)) || "";
}

/** Queue one event. Never throws: the log must not get in the way of practice. */
export async function logEvent(type, data = {}) {
  try {
    if (!(await syncEnabled())) return;
    const sectionId = data.sectionId !== undefined ? data.sectionId : await sectionOf(data.itemId);
    await db.put("syncQueue", { kind: "event", payload: { eid: uuid(), t: new Date().toISOString(), type, ...data, sectionId }, tries: 0, nextAt: 0 });
    clearTimeout(timer);
    timer = setTimeout(() => flushEvents(), 5000);
  } catch (e) { console.warn("log skipped", e); }
}

/** Send waiting events in batches; they leave the queue only when the server confirms them. */
export async function flushEvents() {
  if (sending || !navigator.onLine) return;
  sending = true;
  try {
    if (!(await syncEnabled())) return;
    const profile = await db.get("profile", "me");
    if (!profile || !profile.studentId || !profile.token || profile.needsSignIn) return;
    const cfg = await content.config();
    for (let round = 0; round < 50; round++) {
      let events = (await db.all("syncQueue")).filter((q) => q.kind === "event");
      if (events.length > MAX_EVENTS) {
        for (const old of events.slice(0, events.length - MAX_EVENTS)) await db.del("syncQueue", old.qid);
        events = events.slice(-MAX_EVENTS);
      }
      if (!events.length) return;
      const batch = events.slice(0, BATCH);
      await api("activity", { studentId: profile.studentId, token: profile.token, app: APP, version: cfg.appVersion, events: batch.map((q) => q.payload) });
      for (const q of batch) await db.del("syncQueue", q.qid);
    }
  } catch { /* offline, an older server, or a sign-in problem: the events wait */ } finally { sending = false; }
}

/** Count minutes of active use (page visible and touched in the last minute), per section. */
export function startTracking() {
  let lastTouch = Date.now();
  const minutes = new Map();
  const touch = () => { lastTouch = Date.now(); };
  for (const ev of ["pointerdown", "keydown", "scroll", "touchstart"]) window.addEventListener(ev, touch, { passive: true, capture: true });
  setInterval(async () => {
    if (document.visibilityState !== "visible" || Date.now() - lastTouch > 60000) return;
    const h = decodeURIComponent(location.hash || "");
    if (h.startsWith("#/teacher")) return;
    const parts = h.split("/");
    let sec = "";
    for (const p of parts) { sec = await sectionOf(p); if (sec) break; }
    const k = sec || (h.startsWith("#/review") ? "Review" : h.startsWith("#/timed") ? "Timed paper" : "");
    minutes.set(k, (minutes.get(k) || 0) + 0.5);
  }, 30000);
  const save = async () => {
    const entries = [...minutes.entries()].filter(([, m]) => m > 0);
    minutes.clear();
    for (const [sectionId, m] of entries) await logEvent("time", { sectionId, minutes: m });
  };
  setInterval(save, 5 * 60000);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") save(); });
  window.addEventListener("online", () => flushEvents());
  setInterval(() => flushEvents(), 10 * 60000);
  logEvent("open", { sectionId: "" });
}
