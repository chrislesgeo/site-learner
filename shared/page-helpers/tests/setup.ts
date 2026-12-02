// jsdom has no layout. Give every element the same on-screen box so that
// visibility comes from CSS (display/visibility/hidden) alone.
Element.prototype.getBoundingClientRect = function getBoundingClientRect() {
  return { x: 10, y: 10, width: 100, height: 20, top: 10, left: 10, right: 110, bottom: 30, toJSON() {} } as DOMRect;
};
