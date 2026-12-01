/* 보유 종목 티커칩 표시(2026-12-01 사용자 지시 "티커칩 중에서 보유종목은 색상을 다르게") — td·wm·sa·xw 같은 사본.
   각 서비스의 /api/held-tickers(포트폴리오 보유 수량>0 티커 프록시)를 한 번 받아, 화면의 티커칩 중 보유 종목에
   .held(진한 보라 바탕·테두리·굵은 글자, 포트폴리오 선택색 — 12-01 '조금만 더 강조')를 붙인다. 카드가 나중에 그려져도(무한 스크롤·새로고침) 따라 붙는다.
   보유 목록을 못 받으면 아무것도 바꾸지 않는다(부가 기능). 이 파일을 고치면 네 곳을 같이 고친다(테스트가 대조). */
(function () {
  'use strict';
  var SEL = '.ticker-chip[data-ticker], .ticker-badge[data-ticker]';
  var ALIAS = { GOOG: 'GOOGL' };   // 같은 회사 다른 주식(포트폴리오는 GOOGL)
  var held = null;

  function keyOf(el) {
    var t = String(el.getAttribute('data-quote-ticker') || el.getAttribute('data-ticker') || '').trim().toUpperCase();
    return ALIAS[t] || t;
  }
  function paint(el) {
    var k = keyOf(el);
    var on = !!k && (held.has(k) || held.has(k.replace(/-/g, '.')));
    el.classList.toggle('held', on);
    if (on && !el.hasAttribute('data-held-title')) {
      el.setAttribute('data-held-title', '1');
      el.title = (el.title ? el.title + ' · ' : '') + '보유 종목';
    }
  }
  function scan(node) {
    if (node.nodeType !== 1) return;
    if (node.matches && node.matches(SEL)) paint(node);
    if (node.querySelectorAll) node.querySelectorAll(SEL).forEach(paint);
  }
  function addStyle() {
    if (document.getElementById('held-chip-style')) return;
    var st = document.createElement('style');
    st.id = 'held-chip-style';
    st.textContent =
      ':root { --held-bg: #ddccff; --held-border: #8b63e0; --held-fg: #4c1d95; }' +
      ':root[data-theme="dark"] { --held-bg: #43307a; --held-border: #9a7bea; --held-fg: #ede5ff; }' +
      ':is(.ticker-chip, .ticker-badge).held { background: var(--held-bg) !important; color: var(--held-fg) !important;' +
      ' border: 1px solid var(--held-border) !important; font-weight: 700 !important; }';
    document.head.appendChild(st);
  }

  fetch('/api/held-tickers', { cache: 'no-store' })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (d) {
      if (!d || !Array.isArray(d.tickers) || !d.tickers.length) return;
      held = new Set(d.tickers.map(function (t) { return String(t).toUpperCase(); }));
      addStyle();
      scan(document.body);
      new MutationObserver(function (muts) {
        muts.forEach(function (m) { m.addedNodes.forEach(scan); });
      }).observe(document.body, { childList: true, subtree: true });
    })
    .catch(function () {});
  window.HELD_CHIPS_LOADED = true;
})();
