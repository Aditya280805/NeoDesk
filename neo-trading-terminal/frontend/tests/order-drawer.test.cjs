const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

test('OrderDrawer component and store integration exists', () => {
  const storeContent = fs.readFileSync(path.join(__dirname, '../src/stores/marketStore.ts'), 'utf8')
  assert.match(storeContent, /orderDrawer/i, 'marketStore must include orderDrawer state')
  assert.match(storeContent, /openOrderDrawer/i, 'marketStore must include openOrderDrawer action')
  assert.match(storeContent, /closeOrderDrawer/i, 'marketStore must include closeOrderDrawer action')
  
  const drawerPath = path.join(__dirname, '../src/components/OrderDrawer.tsx')
  assert.ok(fs.existsSync(drawerPath), 'OrderDrawer.tsx must exist')
  const drawerContent = fs.readFileSync(drawerPath, 'utf8')
  assert.match(drawerContent, /TradeTicket/i, 'OrderDrawer must embed TradeTicket')
  assert.match(drawerContent, /closeOrderDrawer/i, 'OrderDrawer must use closeOrderDrawer')
  assert.match(drawerContent, /Escape/i, 'OrderDrawer must listen for Escape key')
})

test('OrderDrawer handles body overflow lock and backdrop dismissal', () => {
  const drawerPath = path.join(__dirname, '../src/components/OrderDrawer.tsx')
  assert.ok(fs.existsSync(drawerPath), 'OrderDrawer.tsx must exist')
  const drawerContent = fs.readFileSync(drawerPath, 'utf8')
  assert.match(drawerContent, /document\.body\.style\.overflow/i, 'OrderDrawer must manage document.body.style.overflow')
  assert.match(drawerContent, /useQuotes/i, 'OrderDrawer must query quotes with useQuotes')
  const workspaceStyles = fs.readFileSync(path.join(__dirname, '../src/styles/workspace.css'), 'utf8')
  assert.match(drawerContent, /order-drawer-sheet/, 'OrderDrawer must use the shared workspace surface')
  assert.match(workspaceStyles, /\.order-drawer-sheet\s*\{[^}]*background:\s*var\(--panel\)/, 'The drawer surface must follow the selected theme')
})
