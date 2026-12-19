// Lint 規則（my-first-business#647）：Next 官方的 core-web-vitals + TypeScript 設定
import { defineConfig, globalIgnores } from 'eslint/config'
import nextVitals from 'eslint-config-next/core-web-vitals'
import nextTs from 'eslint-config-next/typescript'

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    rules: {
      // 圖片都是使用者產生、放在 Cloudinary／Replicate 的遠端圖；next/image 會改走
      // Vercel 的圖片最佳化（有額度、要設 remotePatterns 與 CSP），目前不採用
      '@next/next/no-img-element': 'off',
    },
  },
  {
    // CommonJS 設定檔
    files: ['**/*.js'],
    rules: { '@typescript-eslint/no-require-imports': 'off' },
  },
  globalIgnores(['.next/**', 'out/**', 'build/**', 'next-env.d.ts', 'coverage/**']),
])
