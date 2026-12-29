// A small local outline icon set. No network font or emoji renderer required.
(() => {
  const shapes = {
    '⚡': '<path d="m13 2-9 11h7l-1 9 10-12h-7V2Z"/>',
    '🧵': '<circle cx="12" cy="12" r="9"/><path d="M16 8.5c-1.2-1.4-3.4-1.8-5.2-.9-2.3 1.2-2.3 4.1-.2 5 2.5 1.1 5.6-.2 5.6-2.5 0-2.8-3.5-3.6-5.8-1.7-2.4 2-1.5 6.4 2 7"/>',
    '📥': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 14h5l2 3h4l2-3h5M12 3v8m-3-3 3 3 3-3"/>',
    '📲': '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M10 18h4m-2-13v8m-3-3 3 3 3-3"/>',
    '🌐': '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 4 6 4 9s-1 6-4 9c-3-3-4-6-4-9s1-6 4-9Z"/>',
    '🛡️': '<path d="M12 2 4 5v6c0 5.5 3.5 9 8 11 4.5-2 8-5.5 8-11V5l-8-3Z"/><path d="m9 12 2 2 4-4"/>',
    '💬': '<path d="M20 11.5a8 8 0 0 1-8 8c-1.4 0-2.7-.3-3.9-.9L4 20l1.4-4.1A8 8 0 1 1 20 11.5Z"/><path d="M8 11h8m-8 3h5"/>',
    '🎬': '<rect x="3" y="7" width="18" height="14" rx="2"/><path d="m3 7 2-4h16l-2 4M8 3l-2 4m8-4-2 4m8-4-2 4m-7 4v6l5-3-5-3Z"/>',
    '🌟': '<path d="m12 2 3.1 6.4 7.1 1-5.1 5 1.2 7-6.3-3.3-6.3 3.3 1.2-7-5.1-5 7.1-1L12 2Z"/>',
    '🔥': '<path d="M12 22c4.5 0 7-3 7-7 0-3-1.5-5.4-4-7-.1 2.1-1 3.3-2 3.8C13 7.7 11 5 8 2c.3 4-2 6.2-3 9-1.7 4.8.8 11 7 11Z"/><path d="M12 22c2 0 3-1.4 3-3.2 0-1.5-.8-2.6-2-3.3-.2 1.1-.8 1.8-1.5 2-.1-1.5-.8-2.4-1.5-3.2-.1 1.7-1 2.6-1 4.5 0 1.8 1.1 3.2 3 3.2Z"/>',
    '🍿': '<rect x="5" y="8" width="14" height="13" rx="1"/><path d="M5 8h14M9 8v13m6-13v13M7 8c-2-1-2-4 1-5 1.5-2 3.5-1.5 4 0 1.5-2 4.5-1 5 1 3 0 4 3 2 4"/>',
    '🔞': '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 10h2v6m-2 0h4m3-6h3l1 2-1 1-3 1v2h4"/>',
    '⏱️': '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l3 2M9 2h6m4 3 2-2"/>',
    '♥': '<path d="M20.8 8.6c0 4.7-8.8 11-8.8 11s-8.8-6.3-8.8-11a4.7 4.7 0 0 1 8.8-2.3 4.7 4.7 0 0 1 8.8 2.3Z"/>',
    '🚩': '<path d="M5 22V3m0 1c6-3 8 3 15 0v11c-7 3-9-3-15 0"/>',
    '🔍': '<circle cx="11" cy="11" r="7"/><path d="m16 16 5 5"/>',
  };
  const pattern = /🛡️|⏱️|⚡|🧵|📥|📲|🌐|💬|🎬|🌟|🔥|🍿|🔞|♥|🚩|🔍/g;

  function icon(mark) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'ui-icon');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.8');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    svg.innerHTML = shapes[mark];
    return svg;
  }

  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (node.parentElement?.closest('script, style, option, textarea, svg')) continue;
    if (pattern.test(node.textContent)) nodes.push(node);
    pattern.lastIndex = 0;
  }
  for (const node of nodes) {
    const fragment = document.createDocumentFragment();
    const original = node.textContent;
    let cursor = 0;
    for (const match of original.matchAll(pattern)) {
      if (match.index > cursor) fragment.append(document.createTextNode(original.slice(cursor, match.index)));
      fragment.append(icon(match[0]));
      cursor = match.index + match[0].length;
    }
    if (cursor < original.length) fragment.append(document.createTextNode(original.slice(cursor)));
    node.replaceWith(fragment);
  }
})();
