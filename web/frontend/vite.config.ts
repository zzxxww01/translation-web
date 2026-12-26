import path from 'path';
import { createRequire } from 'node:module';
// 从 vitest/config 导入：它是 vite defineConfig 的超集，多认一个 `test` 字段。
// 用 vite 的版本会让下面的 test 块过不了 tsc -b，进而卡死 npm run build。
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const localRequire = createRequire(import.meta.url);
const mathjaxPackage = localRequire('mathjax-full/package.json') as { version: string };
const cheerioPackage = localRequire('cheerio/package.json');
const cheerioBrowser = cheerioPackage.exports['.'].browser.default as string;

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // MathJax 3's official build constant replaces its Node-only version lookup.
  // Read the installed version; do not hard-code it or suppress eval warnings.
  define: { PACKAGE_VERSION: JSON.stringify(mathjaxPackage.version) },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
      // Juice still uses cheerio-select 2, which expects domutils to re-export isTag.
      'domutils': path.resolve(__dirname, './compat/domutils.js'),
      'domutils-v4': localRequire.resolve('domutils'),
      cheerio: path.resolve(path.dirname(localRequire.resolve('cheerio/package.json')), cheerioBrowser),
    },
  },
  test: {
    // Bundle Juice in jsdom with the same browser entry and aliases as production.
    deps: { optimizer: { client: { enabled: true, include: ['juice'] } } },
    // e2e 用 Playwright 单独跑（npx playwright test）。不排除的话 vitest 会
    // 收集 tests/e2e/*.spec.ts，在没装 @playwright/test 的环境里直接报错。
    exclude: ['**/node_modules/**', '**/dist/**', 'tests/e2e/**'],
  },
  server: {
    port: 8888,
    proxy: {
      // 必须排在 /api 前面：先匹配到的规则生效。与生产 nginx 的分流一致
      '/api/skills': {
        target: 'http://localhost:18090',
        changeOrigin: true,
      },
      '/api': {
        target: 'http://localhost:54321',
        changeOrigin: true,
      },
      '/static': {
        target: 'http://localhost:54321',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    rollupOptions: {
      output: {
        // 2026-11-24：关掉 sourcemap 后 JS 末尾少了 sourceMappingURL 注释，但文件名哈希不变，
        // Cloudflare 按 immutable 缓存着同名旧文件，verify_release 比对不上。换一次哈希字符集，
        // 让所有资源文件名都变掉。以后改构建配置导致「同名不同内容」时也可以这样处理。
        hashCharacters: 'base36',
        manualChunks(id) {
          if (!id.includes('node_modules')) {
            return;
          }

          if (
            id.includes('react-router-dom') ||
            id.includes('react-dom') ||
            id.includes('/react/')
          ) {
            return 'react-vendor';
          }

          if (id.includes('@tanstack/react-query')) {
            return 'query-vendor';
          }

          if (id.includes('lucide-react')) {
            return 'icons-vendor';
          }

          if (id.includes('@radix-ui')) {
            return 'radix-vendor';
          }

          if (
            id.includes('sonner') ||
            id.includes('class-variance-authority') ||
            id.includes('cmdk')
          ) {
            return 'ui-vendor';
          }

          if (
            id.includes('zustand') ||
            id.includes('clsx') ||
            id.includes('tailwind-merge')
          ) {
            return 'state-vendor';
          }
        },
      },
    },
  },
});
