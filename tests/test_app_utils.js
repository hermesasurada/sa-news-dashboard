const assert = require('node:assert/strict');
const utils = require('../static/app-utils.js');

assert.equal(
  utils.escapeHTML('<img src=x onerror="boom">'),
  '&lt;img src=x onerror=&quot;boom&quot;&gt;',
);
assert.equal(utils.safeExternalURL('javascript:alert(1)', 'http://localhost'), '#');
assert.equal(
  utils.safeExternalURL('https://seekingalpha.com/news/1', 'http://localhost'),
  'https://seekingalpha.com/news/1',
);
assert.equal(utils.formatTime('2026-07-17 01:56 KST'), '07/17 01:56');
assert.deepEqual(utils.formatChangePct(1.234), { text: '+1.23%', cls: 'up' });
// 전광판 가격은 소수 첫째 자리, 원·엔은 정수(2026-11-30 사용자 지시)
assert.equal(utils.formatPrice(2.65, 'USD'), '$2.7');
assert.equal(utils.formatPrice(1234.56, 'USD'), '$1,234.6');
assert.equal(utils.formatPrice(88000, 'KRW'), '₩88,000');
assert.equal(utils.formatPrice(12.34, 'HKD'), '12.3 HKD');
assert.equal(utils.formatExtendedMarketState('PRE', '장외'), 'PRE');
assert.equal(utils.formatExtendedMarketState('POSTPOST', '장외'), 'POST');
assert.equal(utils.formatExtendedMarketState('', '장외'), '장외');
// PREPRE(ET 20:00~익일 4:00)는 거래가 없는 시간대이고, 딸려오는 가격은
// 직전 애프터마켓 최종 체결가다. PRE로 쓰면 프리마켓이 도는 것처럼 읽힌다.
assert.equal(utils.formatExtendedMarketState('PREPRE', '장외'), 'POST');
assert.equal(utils.formatExtendedMarketState('REGULAR', '장외'), '장외');
assert.equal(utils.isExtendedMarketState('PREPRE'), true);
assert.equal(utils.isExtendedMarketState('REGULAR'), false);
assert.equal(utils.formatSummaryModel('claude-opus-5'), 'Opus 5');
assert.equal(utils.formatSummaryModel('claude-opus-4-8'), 'Opus 4.8');
assert.equal(utils.formatSummaryModel('claude-sonnet-4-5-20250929'), 'Sonnet 4.5');
assert.equal(utils.formatSummaryModel('claude-opus-5-20260801'), 'Opus 5');
assert.equal(utils.formatSummaryModel('claude-haiku-4-5-20251001'), 'Haiku 4.5');
assert.equal(utils.formatSummaryModel('claude-sonnet-5-5'), 'Sonnet 5.5');
assert.equal(utils.formatSummaryModel('grok-4.7'), 'Grok 4.7');
assert.equal(utils.formatSummaryModel('gpt-6.1-sol'), 'GPT-6.1 Sol');
assert.equal(utils.formatSummaryModel('gpt-6-astra'), 'GPT-6 Astra');

console.log('app-utils: ok');
