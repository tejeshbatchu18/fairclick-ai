// Injected only when the user clicks "Scan this page". Returns the page HTML; sends nothing by itself.
(() => {
  const MAX = 5000000;
  const html = document.documentElement.outerHTML;
  return { html: html.length > MAX ? html.slice(0, MAX) : html, url: location.href, title: document.title };
})();
