/**
 * 守門測試 — frontend/.env.example 不得與程式實際讀取的變數脫節
 *
 * Sub-task: brunella328/my-first-business#610
 *
 * frontend/.env.example 是這次新增的（先前前端完全沒有範本，兩個
 * NEXT_PUBLIC_ 變數沒有任何文件記載），所以也是最容易開始漂移的一份。
 *
 * 後端那側由 backend/tests/test_env_example_in_sync.py 守門，原因見該檔：
 * 稽核時發現 JWT_SECRET_KEY 這種安全關鍵變數整個漏掉。這裡做同一件事。
 */
import { describe, it, expect } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'

const FRONTEND_ROOT = resolve(__dirname, '..')
const ENV_EXAMPLE = join(FRONTEND_ROOT, '.env.example')

const SCAN_DIRS = ['app', 'components', 'lib', 'contexts']
const SOURCE_EXT = ['.ts', '.tsx', '.js', '.jsx']
const SKIP_DIRS = new Set(['node_modules', '.next', 'coverage', '__pycache__'])

function walk(dir: string): string[] {
  let out: string[] = []
  let entries: string[]
  try {
    entries = readdirSync(dir)
  } catch {
    return out
  }
  for (const entry of entries) {
    if (SKIP_DIRS.has(entry)) continue
    const full = join(dir, entry)
    if (statSync(full).isDirectory()) {
      out = out.concat(walk(full))
    } else if (SOURCE_EXT.some(e => entry.endsWith(e))) {
      out.push(full)
    }
  }
  return out
}

/** 程式實際讀取的 NEXT_PUBLIC_ 變數（排除這個測試檔自己） */
function varsReadByCode(): Set<string> {
  const found = new Set<string>()
  for (const dir of SCAN_DIRS) {
    for (const file of walk(join(FRONTEND_ROOT, dir))) {
      if (file === __filename) continue
      const text = readFileSync(file, 'utf8')
      for (const m of text.matchAll(/process\.env\.(NEXT_PUBLIC_[A-Z0-9_]+)/g)) {
        found.add(m[1])
      }
    }
  }
  return found
}

function varsDocumented(): Set<string> {
  const documented = new Set<string>()
  for (const raw of readFileSync(ENV_EXAMPLE, 'utf8').split('\n')) {
    const line = raw.trim()
    if (!line || line.startsWith('#') || !line.includes('=')) continue
    documented.add(line.split('=')[0].trim())
  }
  return documented
}

describe('frontend/.env.example 與程式同步', () => {
  it('範本檔存在', () => {
    expect(() => readFileSync(ENV_EXAMPLE, 'utf8')).not.toThrow()
  })

  it('程式讀得到的 NEXT_PUBLIC_ 變數都有記載', () => {
    const missing = [...varsReadByCode()].filter(v => !varsDocumented().has(v)).sort()
    expect(
      missing,
      `以下變數程式會讀取，但 frontend/.env.example 沒有記載：\n${missing.map(v => `  - ${v}`).join('\n')}`,
    ).toEqual([])
  })

  it('範本列的變數程式都真的讀', () => {
    const unused = [...varsDocumented()].filter(v => !varsReadByCode().has(v)).sort()
    expect(
      unused,
      `以下變數在 frontend/.env.example 有記載，但程式完全不讀：\n${unused.map(v => `  - ${v}`).join('\n')}`,
    ).toEqual([])
  })

  it('掃描邏輯真的找得到變數（有牙）', () => {
    const found = varsReadByCode()
    expect(found.size).toBeGreaterThan(0)
    expect(found).toContain('NEXT_PUBLIC_API_URL')
  })
})
