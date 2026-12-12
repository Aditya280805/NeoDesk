const test = require('node:test')
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const { join } = require('node:path')
const { createElement } = require('react')
const { renderToStaticMarkup } = require('react-dom/server')
const ts = require('typescript')

const source = readFileSync(join(__dirname, '../src/features/chat/Markdown.tsx'), 'utf8')
const compiled = ts.transpileModule(source, {
  compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
}).outputText
const renderer = { exports: {} }
new Function('require', 'exports', compiled)(require, renderer.exports)

function render(content) {
  return renderToStaticMarkup(createElement(renderer.exports.default, { content }))
}

test('renders scrollable GFM tables with numeric alignment and sign colors', () => {
  const html = render('| Position | P&L (₹) |\n| --- | ---: |\n| Call | +₹125 |\n| Put | −₹80 |')
  assert.match(html, /role="region" aria-label="Answer table"/)
  assert.match(html, /<table>/)
  assert.match(html, /<td class="numeric positive"[^>]*>\+₹125<\/td>/)
  assert.match(html, /<td class="numeric negative"[^>]*>−₹80<\/td>/)
})

test('drops HTML and remotely hosted images from model answers', () => {
  const html = render('Read this.\n\n<script>alert(1)</script>\n\n![remote](https://example.com/track.png)')
  assert.match(html, /Read this/)
  assert.doesNotMatch(html, /<script|<img|track\.png|alert\(1\)/)
})
