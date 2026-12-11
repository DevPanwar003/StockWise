import { createCipheriv, createDecipheriv, randomBytes } from 'node:crypto'
import { createWriteStream } from 'node:fs'
import { chmod, link, mkdtemp, open, rm } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { pipeline } from 'node:stream/promises'

const magic = Buffer.from('SWBACKUP1')
const nonceSize = 12
const tagSize = 16
const headerSize = magic.length + nonceSize

async function transfer(input, output, key, mode) {
  const directory = await mkdtemp(join(dirname(output), '.stockwise-crypto-'))
  const staged = join(directory, 'payload')
  try {
    await chmod(directory, 0o700)
    const source = await open(input, 'r')
    try {
      const stat = await source.stat()
      if (!stat.isFile()) throw new Error('Input must be a regular file.')
      if (mode === 'encrypt') {
        const nonce = randomBytes(nonceSize)
        const header = Buffer.concat([magic, nonce])
        const cipher = createCipheriv('aes-256-gcm', key, nonce)
        cipher.setAAD(header)
        const destination = await open(staged, 'wx', 0o600)
        try { await destination.writeFile(header) } finally { await destination.close() }
        await pipeline(source.createReadStream({ autoClose: false }), cipher, createWriteStream(staged, { flags: 'a' }))
        const tail = await open(staged, 'a')
        try { await tail.writeFile(cipher.getAuthTag()) } finally { await tail.close() }
      } else {
        if (stat.size <= headerSize + tagSize) throw new Error('Invalid encrypted archive.')
        const header = Buffer.alloc(headerSize)
        const tag = Buffer.alloc(tagSize)
        if ((await source.read(header, 0, header.length, 0)).bytesRead !== header.length ||
            (await source.read(tag, 0, tag.length, stat.size - tagSize)).bytesRead !== tag.length ||
            !header.subarray(0, magic.length).equals(magic)) throw new Error('Invalid encrypted archive.')
        const decipher = createDecipheriv('aes-256-gcm', key, header.subarray(magic.length))
        decipher.setAAD(header)
        decipher.setAuthTag(tag)
        await pipeline(source.createReadStream({ autoClose: false, start: headerSize, end: stat.size - tagSize - 1 }),
          decipher, createWriteStream(staged, { flags: 'wx', mode: 0o600 }))
      }
      await link(staged, output)
    } finally { await source.close() }
  } finally { await rm(directory, { recursive: true, force: true }) }
}

const [mode, keyFile, input, output, ...extra] = process.argv.slice(2)
try {
  if (!['encrypt', 'decrypt'].includes(mode) || !keyFile || !input || !output || extra.length) {
    throw new Error('Usage: node scripts/recovery-crypt.mjs encrypt|decrypt KEY INPUT NEW_OUTPUT')
  }
  const keyPath = await open(keyFile, 'r')
  let key
  try {
    const stat = await keyPath.stat()
    if (!stat.isFile() || stat.size !== 32 || (process.platform !== 'win32' && (stat.mode & 0o077))) {
      throw new Error('Use a private 32-byte encryption key file.')
    }
    key = await keyPath.readFile()
  } finally { await keyPath.close() }
  try {
    if (key.length !== 32) throw new Error('Use a private 32-byte encryption key file.')
    await transfer(resolve(input), resolve(output), key, mode)
  } finally { key.fill(0) }
} catch (error) {
  console.error(error.code === 'EEXIST' ? 'Output already exists.' :
    error.message === 'Unsupported state or unable to authenticate data' ? 'Archive authentication failed.' : error.message)
  process.exitCode = 1
}
