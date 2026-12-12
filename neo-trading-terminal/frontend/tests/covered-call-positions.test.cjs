const test = require('node:test')
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')

test('Covered Calls exposes Positions and renders the selected position view', () => {
  const source = readFileSync(require.resolve('../src/components/CoveredCalls.tsx'), 'utf8')
  const page = readFileSync(require.resolve('../src/pages/opportunities.tsx'), 'utf8')
  assert.match(page, /tab === 'My short calls'.*<PositionView strategy="covered_call"/)
  assert.match(source, /positions\?account=/)
  assert.match(source, /Share coverage/)
})
