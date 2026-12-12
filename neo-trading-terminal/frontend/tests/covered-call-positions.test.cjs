const test = require('node:test')
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')

test('Covered Calls exposes Positions and renders the selected position view', () => {
  const source = readFileSync(require.resolve('../src/components/CoveredCalls.tsx'), 'utf8')
  assert.match(source, /setTab\('positions'\)\}>Positions<\/button>/)
  assert.match(source, /tab === 'positions' && <PositionView strategy=\{definition.strategy_key\}/)
})
