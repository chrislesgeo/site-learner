import { readFileSync } from "node:fs";
import { join } from "node:path";

export const ROOT = join(import.meta.dirname, "..", "..", "..");

/** Replace the document with `html` (scripts are not run). */
export function load(html: string): void {
  const doc = new DOMParser().parseFromString(html, "text/html");
  document.head.innerHTML = doc.head.innerHTML;
  document.body.innerHTML = doc.body.innerHTML;
}

export function fixture(rel: string): string {
  return readFileSync(join(ROOT, "fixtures", "sites", rel), "utf8");
}

/** jsdom has no elementFromPoint: make it return `el` (or null). */
export function pointAt(el: Element | null): void {
  (document as unknown as { elementFromPoint: () => Element | null }).elementFromPoint = () => el;
}

// The shop's layout, close to fixtures/sites/shop/layout.html as rendered by the server.
export function shopPage(content: string, opts: { drift?: boolean; banner?: boolean } = {}): string {
  const l = opts.drift
    ? { search: "Find products", tid: "search-input", btn: "Find" }
    : { search: "Search", tid: "search", btn: "Search" };
  const banner = opts.banner
    ? `<div id="cookie-banner" role="dialog" aria-label="Cookie consent">
         <form method="post" action="/consent"><button type="submit" id="accept">Accept all</button></form>
         <form method="post" action="/consent"><button type="submit" id="reject">Reject all</button></form></div>`
    : "";
  return `<!doctype html><html><head><title>Shop</title></head><body>
    <header><form role="search" action="/search" method="get">
      <input type="search" name="q" aria-label="${l.search}" placeholder="${l.search}" data-testid="${l.tid}">
      <button type="submit">${l.btn}</button></form>
      <nav aria-label="Main"><a href="/search?category=shoes">Shoes</a> <a href="/cart" data-testid="cart-link">Cart (0)</a></nav>
    </header><main>${content}</main>${banner}</body></html>`;
}

export const ITEM = (drift = false) => `<article><h1>Trail Runner X</h1><p class="price" data-testid="price">$89.00</p>
  <form method="post" action="/cart/add"><input type="hidden" name="item" value="trail-runner-x">
  <label>Quantity <input type="number" name="qty" value="1"></label>
  <button type="submit" data-testid="${drift ? "add-to-bag" : "add-to-cart"}">${drift ? "Add to bag" : "Add to cart"}</button>
  </form></article>`;

export const CART = (drift = false) => `<h1>Your cart</h1><table><tbody><tr data-testid="cart-line"><td>Trail Runner X</td></tr></tbody></table>
  <p data-testid="subtotal">Subtotal: $89.00</p>
  <form method="post" action="/order"><button type="submit" data-testid="${drift ? "complete-purchase" : "checkout"}">${drift ? "Complete purchase" : "Place order"}</button></form>`;

export const LOGIN = `<form method="post" action="/login"><label for="email">Email</label><input id="email" type="email" name="email">
  <label for="password">Password</label><input id="password" type="password" name="password" autocomplete="current-password">
  <button type="submit">Sign in</button></form>`;
