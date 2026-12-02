// Recorder content script (SPEC §4.8). Registered only while a builder records,
// only on the granted origin being recorded. Runs in an isolated world.
//
// Captures clicks, typed values (at change / blur / Enter), Enter/Escape/Tab and
// <select> changes, with every locator for the element (role+name, test id,
// label, text, CSS) and its rect, plus a page snapshot when a page loads.
// - Password and payment fields: recorded as `secret`, never with a value.
// - A click (or Enter) that would trigger a final action is blocked, and the
//   element is sent as the recording's final_target: nobody has to place a
//   real order to teach checkout.

import { actionable, guardInfo, isPassword, isPayment, rectOf } from "../../shared/page-helpers/src/core";
import { bundleOf, focusInfo, snapshot } from "../../shared/page-helpers/src/helpers";

type Target = ReturnType<typeof bundleOf> & { rect: { x: number; y: number; width: number; height: number } };

declare global {
  interface Window {
    __siteLearnerRecorder?: boolean;
  }
}

function send(msg: Record<string, unknown>): void {
  chrome.runtime.sendMessage({ kind: "rec_event", ...msg }).catch(() => undefined);
}

const targetOf = (el: Element): Target => ({ ...bundleOf(el), rect: rectOf(el) });

const isField = (el: Element): el is HTMLInputElement | HTMLTextAreaElement =>
  (el instanceof HTMLInputElement && !["button", "submit", "reset", "image", "checkbox", "radio", "file", "hidden"]
    .includes(el.type)) || el instanceof HTMLTextAreaElement;

// Typed values are flushed once, when the builder leaves the field (or presses Enter).
const pending = new Map<Element, string>();
const lastSent = new WeakMap<Element, string>(); // Enter then change: the same value, sent once
let lastKeyAt = 0; // Enter/Space: Chrome follows with a synthetic click on the button they activate

function flush(el: Element): void {
  if (!pending.has(el)) return;
  const value = pending.get(el) ?? "";
  pending.delete(el);
  if (lastSent.get(el) === value) return;
  lastSent.set(el, value);
  const secret = isPassword(el) || isPayment(el);
  send({
    event: {
      type: "input", target: targetOf(el), value_kind: secret ? "secret" : "literal",
      ...(secret ? {} : { value }),
    },
  });
}

function flushAll(): void {
  for (const el of [...pending.keys()]) flush(el);
}

function blockFinal(ev: Event, el: Element): void {
  ev.preventDefault();
  ev.stopImmediatePropagation();
  flushAll();
  send({ final_target: targetOf(el) });
}

function start(): void {
  if (window.__siteLearnerRecorder) return;
  window.__siteLearnerRecorder = true;

  // Clicks: capture phase on window, before the page's own handlers.
  window.addEventListener("click", (ev) => {
    const at = ev.target instanceof Element ? ev.target : null;
    if (!at || !ev.isTrusted) return;
    const el = actionable(at);
    if (guardInfo(el).final) return blockFinal(ev, el);
    // A click with no mouse behind it (detail 0) right after Enter/Space is the key's
    // own activation (e.g. implicit form submission): the key is already recorded.
    if (ev.detail === 0 && performance.now() - lastKeyAt < 300) return;
    for (const p of [...pending.keys()]) if (p !== el) flush(p);
    if (el instanceof HTMLSelectElement) return; // its change event carries the choice
    send({ event: { type: "click", target: targetOf(el) } });
  }, true);

  window.addEventListener("input", (ev) => {
    const el = ev.target instanceof Element ? ev.target : null;
    if (el && isField(el)) pending.set(el, (el as HTMLInputElement).value);
  }, true);

  window.addEventListener("change", (ev) => {
    const el = ev.target instanceof Element ? ev.target : null;
    if (!el) return;
    if (el instanceof HTMLSelectElement) {
      const opt = el.selectedOptions[0];
      const secret = isPayment(el);
      send({
        event: {
          type: "select", target: targetOf(el), value_kind: secret ? "secret" : "literal",
          ...(secret ? {} : { value: opt ? opt.value : el.value }),
          options: Array.from(el.options).slice(0, 100).map((o) => ({ value: o.value, label: o.label.trim() })),
        },
      });
    } else if (isField(el)) {
      if (lastSent.get(el) === el.value) return;
      pending.set(el, el.value);
      flush(el);
    }
  }, true);

  window.addEventListener("focusout", (ev) => {
    const el = ev.target instanceof Element ? ev.target : null;
    if (el) flush(el);
  }, true);

  window.addEventListener("keydown", (ev) => {
    if (!ev.isTrusted || !["Enter", "Escape", "Tab"].includes(ev.key)) return;
    const el = ev.target instanceof Element ? ev.target : null;
    if (ev.key === "Enter") {
      const fi = focusInfo({}) as { enter_target?: { final?: boolean } | null };
      if (fi.enter_target?.final && el) return blockFinal(ev, el);
    }
    if (el) flush(el);
    if (ev.key === "Enter") lastKeyAt = performance.now();
    send({ event: { type: "key", key: ev.key, ...(el ? { target: targetOf(el) } : {}) } });
  }, true);

  // A form submitted some other way, e.g. by script on a final button: block that too.
  window.addEventListener("submit", (ev) => {
    const submitter = (ev as SubmitEvent).submitter;
    if (submitter && guardInfo(submitter).final) blockFinal(ev, submitter);
  }, true);

  window.addEventListener("pagehide", flushAll, true);

  const snap = () => {
    const s = snapshot({ max_items: 120 }) as { url: string; text: string };
    send({ snapshot: { url: s.url, refs: s.text } });
  };
  if (document.readyState === "complete") snap();
  else window.addEventListener("load", snap, { once: true });
}

start();
