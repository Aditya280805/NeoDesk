const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

test('light theme uses the supplied Wealthh palette and dark mode uses graphite', () => {
  const css = fs.readFileSync(path.join(__dirname, '../src/styles/tokens.css'), 'utf8')
  const light = css.match(/:root\s*\{([^}]+)\}/)[1]
  const dark = css.match(/html\.dark, \.auth-page\s*\{([^}]+)\}/)[1]
  assert.match(light, /--text:\s*#0e2038/i)
  assert.match(light, /--bg:\s*#ffffff/i)
  assert.match(light, /--line:\s*#dbe2ee/i)
  assert.match(light, /--accent:\s*#1b4b8f/i)
  assert.match(light, /--accent-tint:\s*#e7eef9/i)
  assert.match(dark, /--bg:\s*#1b1b1c/i)
  assert.match(dark, /--surface-1:\s*#222222/i)
  assert.match(dark, /--text:\s*#f2f1ed/i)
  assert.match(dark, /--accent:\s*#b5c6b7/i)
})

test('market pages inherit the shared palette in either theme', () => {
  const css = fs.readFileSync(path.join(__dirname, '../src/styles/market.css'), 'utf8')
  assert.match(css, /--market-surface:\s*var\(--panel\)/)
  assert.match(css, /--market-soft:\s*var\(--panel-hover\)/)
  assert.match(css, /--market-line:\s*var\(--line\)/)
  assert.match(css, /--market-text:\s*var\(--text\)/)
  assert.match(css, /--market-muted:\s*var\(--muted\)/)
  assert.match(css, /--market-blue:\s*var\(--accent\)/)
})
