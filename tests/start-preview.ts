import { spawn, type ChildProcess } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import { preview } from 'vite'

function apiAddress(child: ChildProcess) {
  return new Promise<string>((resolve, reject) => {
    const stdout = createInterface({ input: child.stdout! })
    const timeout = setTimeout(() => finish(new Error('StockWise API startup timed out.')), 45000)
    const exited = (code: number | null) => finish(new Error(`StockWise API exited during startup (code ${code}).`))
    const finish = (result: string | Error) => {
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
      const prefix = 'STOCKWISE_TEST_API='
      if (line.startsWith(prefix)) finish(line.slice(prefix.length))
    })
  })
}

export default async function startPreview() {
  const backend = fileURLToPath(new URL('../backend/', import.meta.url))
  const localPython = join(backend, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  const python = process.env.STOCKWISE_TEST_PYTHON || localPython
  if (python === localPython && !existsSync(localPython)) throw new Error('Create backend/.venv first. See the StockWise README.')
  const storage = await mkdtemp(join(tmpdir(), 'stockwise-browser-'))
  const env = { ...process.env, STOCKWISE_READ_ONLY: "false", STOCKWISE_STORAGE: storage, STOCKWISE_MAX_UPLOAD_BYTES: String(25 * 1024 * 1024) }
  delete (env as NodeJS.ProcessEnv).STOCKWISE_DATABASE_URL
  const api = spawn(python, ['-m', 'tests.serve_browser'], { cwd: backend, env, stdio: ['ignore', 'pipe', 'inherit'] })
  const apiClosed = new Promise<void>(resolve => { api.once('close', () => resolve()) })
  async function cleanup() {
    const fallback = setTimeout(() => {
      if (api.exitCode === null && api.signalCode === null && api.pid) api.kill()
    }, 8000)
    await writeFile(join(storage, 'stop-browser-api'), '')
    try { await apiClosed } finally { clearTimeout(fallback) }
    await rm(storage, { recursive: true, force: true, maxRetries: 4, retryDelay: 150 })
  }

  try {
    const target = await apiAddress(api)
    const server = await preview({ preview: { host: '127.0.0.1', port: 0, strictPort: true, proxy: { '/api': target } } })
    const address = server.httpServer.address()
    if (!address || typeof address === 'string') {
      await server.close()
      throw new Error('StockWise preview did not bind to a TCP port.')
    }
    process.env.STOCKWISE_TEST_URL = `http://127.0.0.1:${address.port}`
    return async () => {
      try { await server.close() } finally { await cleanup() }
    }
  } catch (error) {
    await cleanup()
    throw error
  }
}





