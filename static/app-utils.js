(function attachSAUtils(globalObject) {
  'use strict';

  function escapeHTML(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function safeExternalURL(value, baseURL) {
    try {
      const fallbackBase = baseURL
        || (globalObject.location && globalObject.location.origin)
        || 'http://localhost';
      const url = new URL(String(value || ''), fallbackBase);
      return (url.protocol === 'http:' || url.protocol === 'https:') ? url.href : '#';
    } catch (error) {
      return '#';
    }
  }

  function formatTime(value) {
    if (!value) return '';
    const match = String(value).match(/(\d{4})-(\d{2})-(\d{2}) (\d{2}:\d{2})/);
    if (!match) return String(value);
    return `${match[2]}/${match[3]} ${match[4]}`;
  }

  function formatPrice(price, currency) {
    if (price == null || !Number.isFinite(Number(price))) return '—';
    const number = Number(price);
    const normalizedCurrency = String(currency || '').toUpperCase();
    if (normalizedCurrency === 'KRW') return `₩${Math.round(number).toLocaleString('ko-KR')}`;
    // 전광판 가격은 소수 첫째 자리(2026-11-30 사용자 지시), 원·엔은 정수
    const oneDecimal = number.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    if (normalizedCurrency === 'USD') return `$${oneDecimal}`;
    if (normalizedCurrency === 'EUR') return `€${oneDecimal}`;
    if (normalizedCurrency === 'JPY') return `¥${Math.round(number).toLocaleString('en-US')}`;
    const suffix = normalizedCurrency ? ` ${normalizedCurrency}` : '';
    return `${oneDecimal}${suffix}`;
  }

  function formatChangePct(value) {
    if (value == null || !Number.isFinite(Number(value))) return { text: '—', cls: 'flat' };
    const number = Number(value);
    const cls = number > 0 ? 'up' : number < 0 ? 'down' : 'flat';
    return { text: `${number > 0 ? '+' : ''}${number.toFixed(2)}%`, cls };
  }

  function formatExtendedMarketState(value, fallbackLabel) {
    const state = String(value || '').trim().toUpperCase();
    // Yahoo marketState는 하루를 여섯으로 나눈다(ET 기준):
    //   PREPRE 20:00~익일 4:00 / PRE 4:00~9:30 / REGULAR 9:30~16:00
    //   POST 16:00~20:00 / POSTPOST 20:00~
    // PREPRE·POSTPOST는 거래가 없는 시간대이고, 이때 딸려오는 가격은
    // 프리마켓 값이 아니라 '직전 애프터마켓 최종 체결가'다. PREPRE를
    // startsWith('PRE')로 잡아 PRE라고 쓰면 지금 프리마켓이 도는 것처럼
    // 읽히므로, 두 구간 모두 POST로 표시한다.
    if (state === 'PREPRE' || state.includes('POST')) return 'POST';
    if (state.startsWith('PRE')) return 'PRE';
    return String(fallbackLabel || '').trim() || '장외';
  }

  function isExtendedMarketState(value) {
    const state = String(value || '').trim().toUpperCase();
    return state.startsWith('PRE') || state.includes('POST');
  }

  function formatSummaryModel(value) {
    const model = String(value || '');
    if (!model) return '';
    const claude = model.match(/^claude-(opus|sonnet|haiku)-(\d+)(?:-(\d{1,2}))?(?:-|$)/i);
    if (claude) {
      const family = claude[1][0].toUpperCase() + claude[1].slice(1).toLowerCase();
      const version = claude[3] ? `${claude[2]}.${claude[3]}` : claude[2];
      return `${family} ${version}`;          // 제공사명(Claude) 없이 모델명만(2026-10-12 사용자 지시)
    }
    if (model.startsWith('claude')) return 'Claude';
    const grok = model.match(/^grok-([\d.]+)/);
    if (grok) return `Grok ${grok[1]}`;
    if (model.startsWith('grok')) return 'Grok';
    const gpt = model.match(/^gpt-([\d.]+)(?:-([a-z]+))?$/i);
    if (gpt) return `GPT-${gpt[1]}` + (gpt[2] ? ` ${gpt[2][0].toUpperCase()}${gpt[2].slice(1)}` : '');
    // gemini-4-hydrogen → 'Gemini 4 Hydrogen', gemini-3.5-flash-lite → 'Gemini 3.5 Flash Lite'(2026-11-16)
    const gemini = model.match(/^gemini-([\d.]+)((?:-[a-z0-9]+)*)$/i);
    if (gemini) return `Gemini ${gemini[1]}` + gemini[2].split('-').filter(Boolean)
      .map((w) => ` ${w[0].toUpperCase()}${w.slice(1)}`).join('');
    return model;
  }

  const api = {
    escapeHTML,
    escapeAttr: escapeHTML,
    safeExternalURL,
    formatTime,
    formatPrice,
    formatChangePct,
    formatExtendedMarketState,
    isExtendedMarketState,
    formatSummaryModel,
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else globalObject.SAUtils = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);

/* 한글 표기를 고른 인물(2026-12-13 사용자 지시 'wm·sa에도 한글 표기' — yt·td 인명 소개 창에서 고른 것, 공용
   persons.prefer_korean). 서버가 index.html에 넣는 SA_KO_NAMES = [{id, display: {로마자 표기: 한글}}]. 카드 요약 글자만 바꾸고
   (제목·DB 원문은 그대로) 낱말 안·주소·해시태그는 두며, 한 낱말 표기(성)는 앞에 다른 로마자 낱말이 붙으면(Melania Trump),
   어떤 표기든 뒤에 대문자 낱말·Jr가 이어지면(Trump Media·Trump Jr.) 둔다 — yt·td·wm과 같은 규칙. */
const _KO_PAIRS = (window.SA_KO_NAMES || []).flatMap(p => Object.entries(p.display || {})).filter(([f, ko]) => f && ko)
  .sort((a, b) => b[0].length - a[0].length);
const _KO_MAP = new Map(_KO_PAIRS);
const _KO_RE = _KO_PAIRS.length
  ? new RegExp('(' + _KO_PAIRS.map(([f]) => f.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'g') : null;
function _koNameOk(text, at, form) {
  const prev = text[at - 1] || ' ', next = text[at + form.length] || ' ';
  if (/[가-힣A-Za-z0-9_\/@#.]/.test(prev) || /[A-Za-z0-9_\/]/.test(next)) return false;
  // 하이픈은 건너편이 로마자·숫자일 때만 막는다(주소 Elon-Musk·Trump-Xi는 두고 Musk-트럼프는 바꾼다)
  if ((prev === '-' && /[A-Za-z0-9]/.test(text[at - 2] || '')) || (next === '-' && /[A-Za-z0-9]/.test(text[at + form.length + 1] || ''))) return false;
  if (/^\s+(?:[A-Z][a-z]|Jr\b|Sr\b)/.test(text.slice(at + form.length))) return false;
  return /\s/.test(form) || !/[A-Z][A-Za-z.]*\s+$/.test(text.slice(0, at));
}
function koNames(text) {
  if (!_KO_RE || !text) return text;
  return String(text).replace(_KO_RE, (m, _g, at, whole) => (_koNameOk(whole, at, m) ? _KO_MAP.get(m) : m));
}
