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
