import { randomBytes } from 'node:crypto'
import { mkdir, writeFile } from 'node:fs/promises'

const directory = new URL('../.secrets/', import.meta.url)
await mkdir(directory, { recursive: true, mode: 0o700 })
for (const name of ['postgres_admin_password.txt', 'postgres_app_password.txt', 'postgres_runtime_password.txt']) {
  try {
    // A private host directory protects files that non-root containers must read.
    await writeFile(new URL(name, directory), randomBytes(32).toString('base64url') + '\n', { flag: 'wx', mode: 0o644 })
    process.stdout.write(`Created .secrets/${name}\n`)
  } catch (error) {
    if (error.code !== 'EEXIST') throw error
    process.stdout.write(`Kept existing .secrets/${name}\n`)
  }
}
