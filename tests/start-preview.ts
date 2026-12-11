import { spawn, type ChildProcess } from 'node:child_process'
import { existsSync } from 'node:fs'
import { lstat, mkdtemp, realpath, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import { preview } from 'vite'

const prefix = 'stockwise-test-'

export async function createWorkspace() {
  const parent = await realpath(tmpdir())
  const path = await mkdtemp(join(parent, prefix))
  const original = await lstat(path)
  return {
    path,
    async cleanup() {
      const current = await lstat(path)
      if (!current.isDirectory() || current.isSymbolicLink() || dirname(path) !== parent ||
          await realpath(path) !== path || current.dev !== original.dev || current.ino !== original.ino) {
        throw new Error('Refusing to remove a replaced test workspace.')
      }
      await rm(path, { recursive: true, force: false, maxRetries: 4, retryDelay: 150 })
    },
  }
}

export function testEnvironment(environment: NodeJS.ProcessEnv) {
  return Object.fromEntries(Object.entries(environment).filter(([name]) =>
    !/^(STOCKWISE_|PG|DATABASE_URL$|PYTHONPATH$|PYTHONHOME$)/i.test(name)))
}

function apiAddress(child: ChildProcess) {
  return new Promise<string>((resolve, reject) => {
    const stdout = createInterface({ input: child.stdout! })
    const timeout = setTimeout(() => finish(new Error('StockWise API startup timed out.')), 45000)
    const exited = () => finish(new Error('StockWise API exited during startup.'))
    function finish(result: string | Error) {
      clearTimeout(timeout)
      child.removeListener('error', finish)
      child.removeListener('exit', exited)
      stdout.close()
      if (typeof result === 'string') resolve(result)
      else reject(result)
    }
    child.once('error', finish)
    child.once('exit', exited)
    stdout.on('line', line => {
      const match = /^STOCKWISE_TEST_API=(http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4}))$/.exec(line)
      if (match && Number(match[2]) <= 65535) finish(match[1])
    })
  })
}

export function checkoutPaths() {
  const backend = fileURLToPath(new URL('../backend/', import.meta.url))
  const root = fileURLToPath(new URL('../', import.meta.url))
  const localPython = join(backend, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  return { backend, root, localPython }
}

export default async function startPreview() {
  const { backend, root, localPython } = checkoutPaths()
  const python = process.env.STOCKWISE_TEST_PYTHON || localPython
  delete process.env.STOCKWISE_TEST_URL
  if (python === localPython && !existsSync(localPython)) throw new Error('Create backend/.venv first. See the StockWise README.')
  const workspace = await createWorkspace()
  let server: Awaited<ReturnType<typeof preview>> | undefined
  let cleanup = workspace.cleanup
  try {
    const api = spawn(python, ['-B', '-m', 'tests.serve_browser', workspace.path], {
      cwd: backend, env: testEnvironment(process.env), stdio: ['pipe', 'pipe', 'inherit'],
    })
    const closed = new Promise<void>(resolve => { api.once('close', () => resolve()) })
    api.stdin!.on('error', () => { /* The child can close its pipe before teardown. */ })
    cleanup = async () => {
      const fallback = setTimeout(() => {
        if (api.exitCode === null && api.signalCode === null && api.pid) api.kill()
      }, 8000)
      api.stdin!.end()
      try { await closed } finally { clearTimeout(fallback) }
      await workspace.cleanup()
    }
    const target = await apiAddress(api)
    server = await preview({ configFile: false, root,
      build: { outDir: process.env.STOCKWISE_TEST_DIST || "dist" },
      preview: { host: '127.0.0.1', port: 0, strictPort: true, proxy: { '/api': { target, changeOrigin: false } } },
    })
    const address = server.httpServer.address()
    if (!address || typeof address === 'string' || address.address !== '127.0.0.1') {
      throw new Error('StockWise preview did not bind to its own loopback socket.')
    }
    process.env.STOCKWISE_TEST_URL = 'http://127.0.0.1:' + address.port
  } catch (error) {
    try { await server?.close() } finally { await cleanup() }
    throw error
  }
  return async () => {
    delete process.env.STOCKWISE_TEST_URL
    try { await server?.close() } finally { await cleanup() }
  }
}
