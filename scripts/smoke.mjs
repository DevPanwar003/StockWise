const base = new URL(process.argv[2] ?? 'http://127.0.0.1:8080')
async function check(path, type) {
  const response = await fetch(new URL(path, base), { redirect: 'error' })
  if (!response.ok || !response.headers.get('content-type')?.includes(type)) {
    throw new Error(`${path} failed with HTTP ${response.status}`)
  }
  return response
}
const live = await (await check('/api/health/live', 'application/json')).json()
const ready = await (await check('/api/health/ready', 'application/json')).json()
const mode = await (await check('/api/capabilities', 'application/json')).json()
const page = await check('/forecast-studio', 'text/html')
if (live.status !== 'alive' || ready.status !== 'ready' || !(await page.text()).includes('<div id="root">')) {
  throw new Error('The API or SPA fallback returned an unexpected body.')
}
if (!page.headers.get('content-security-policy')) throw new Error('The production frontend did not send a CSP.')
const protectedData = await fetch(new URL('/api/datasets', base), { redirect: 'error' })
if (protectedData.status !== 401) throw new Error('The unauthenticated dataset API did not deny access.')
process.stdout.write(`SPA fallback, CSP, API routes, liveness and readiness passed (read_only=${mode.read_only}).\n`)
