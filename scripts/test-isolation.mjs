import assert from 'node:assert/strict'
import { mkdir, rename, writeFile, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { test } from 'node:test'
import { createWorkspace, testEnvironment } from '../tests/start-preview.ts'

test('test child never inherits database, secrets, calendar or workspace settings', () => {
  const env = testEnvironment({
    Path: 'test-path', STOCKWISE_DB_HOST: 'sentinel.invalid', stockwise_db_password_file: 'sentinel',
    STOCKWISE_POSTGRES_APP_SECRET_FILE: 'sentinel', STOCKWISE_HOLIDAY_CALENDAR: 'sentinel',
    STOCKWISE_DATABASE_URL: 'sentinel', STOCKWISE_STORAGE: 'sentinel', STOCKWISE_TEST_URL: 'sentinel',
    DATABASE_URL: 'sentinel', PGHOST: 'sentinel', PYTHONPATH: 'sentinel', PYTHONHOME: 'sentinel',
  })
  assert.deepEqual(env, { Path: 'test-path' })
})

test('workspace cleanup refuses a replaced directory and preserves another session', async () => {
  const workspace = await createWorkspace()
  const other = await createWorkspace()
  const saved = join(other.path, 'original')
  const marker = join(other.path, 'sentinel')
  await writeFile(marker, 'keep')
  await rename(workspace.path, saved)
  await mkdir(workspace.path)
  try {
    await assert.rejects(workspace.cleanup(), /replaced test workspace/)
    assert.equal(await readFile(marker, 'utf8'), 'keep')
  } finally {
    await (await import('node:fs/promises')).rmdir(workspace.path)
    await rename(saved, workspace.path)
    await workspace.cleanup()
    await other.cleanup()
  }
})
