const paths = {
  library:
    '<rect x="3" y="4" width="4" height="16" rx="1"/><rect x="9" y="4" width="4" height="16" rx="1"/><path d="m15 6 3-1 4 14-3 1z"/>',
  activity: '<path d="M2 12h5l3-8 4 16 3-9h5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  export: '<path d="M12 15V3m-4 4 4-4 4 4M5 13v7h14v-7"/>',
  rewind: '<path d="M5 5v14m13-14L8 12l10 7z"/>',
  play: '<path fill="currentColor" stroke="none" d="M6 3.9a1 1 0 0 1 1.5-.8l13.1 8.1a1 1 0 0 1 0 1.6l-13.1 8.1a1 1 0 0 1-1.5-.8z"/>',
  pause:
    '<path fill="currentColor" stroke="none" d="M6 4h4v16H6zm8 0h4v16h-4z"/>',
  loop: '<path d="M4 11V8a3 3 0 0 1 3-3h11l-3-3m3 3-3 3m5 5v3a3 3 0 0 1-3 3H6l3 3m-3-3 3-3"/>',
  captions:
    '<rect x="2" y="4" width="20" height="16" rx="3"/><path d="M10 9H7v6h3m8-6h-3v6h3"/>',
  expand: '<path d="M8 3H3v5m13-5h5v5m0 8v5h-5M8 21H3v-5"/>',
  split: '<path d="M12 3v18M3 8h6v8H3zm12 0h6v8h-6z"/>',
  undo: '<path d="m8 5-5 5 5 5m-5-5h10a6 6 0 0 1 6 7v1"/>',
  redo: '<path d="m16 5 5 5-5 5m5-5H11a6 6 0 0 0-6 7v1"/>',
  zoom: '<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  folder: '<path d="M3 7V5h6l2 2h10v12H3z"/>',
  record: '<circle fill="currentColor" stroke="none" cx="12" cy="12" r="8"/>',
  stop: '<rect x="5" y="5" width="14" height="14" rx="2" fill="currentColor" stroke="none"/>',
  import: '<path d="M12 2v13m-5-5 5 5 5-5M4 15v6h16v-6"/>',
  trash: '<path d="M4 6h16M9 6V3h6v3m3 0-1 15H7L6 6"/>',
  video:
    '<rect x="2" y="5" width="14" height="14" rx="2"/><path d="m16 10 5-3v10l-5-3"/>',
  audio: '<path d="M3 10v4m4-8v12m5-16v20m5-17v14m4-10v6"/>',
  arrow: '<path d="m10 5 7 7-7 7"/>',
  mic: '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11v1a7 7 0 0 0 14 0v-1m-7 8v3m-4 0h8"/>',
  headphones:
    '<path d="M4 13v-2a8 8 0 0 1 16 0v2"/><rect x="3" y="12" width="4" height="8" rx="1"/><rect x="17" y="12" width="4" height="8" rx="1"/>',
  spark:
    '<path d="m12 3 2.8 6.2L21 12l-6.2 2.8L12 21l-2.8-6.2L3 12l6.2-2.8z"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  warning: '<path d="m12 3 10 18H2zM12 9v5m0 2v1"/>',
};
export function icon(name) {
  return (
    '<svg class="ico" aria-hidden="true" viewBox="0 0 24 24">' +
    (paths[name] || "") +
    "</svg>"
  );
}
export function mountIcons(node = document) {
  for (const el of node.querySelectorAll("[data-icon]"))
    el.outerHTML = icon(el.dataset.icon);
}
