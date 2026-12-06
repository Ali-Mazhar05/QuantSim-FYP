import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'
import { configDefaults } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // the MSW mocks read the recorded fixtures of contracts/fixtures (C3), outside this folder
  server: { fs: { allow: ['.', '../contracts/fixtures'] } },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    // e2e/ holds the Playwright suites, which run against a deployed site instead
    exclude: [...configDefaults.exclude, 'e2e/**'],
    // The CI machine also runs the backend suites at the same time; UI tests that click
    // through several screens need more than the 5 s default there
    testTimeout: 30_000,
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/**/*.test.{ts,tsx}', 'src/test/**', 'src/main.tsx'],
      reporter: ['text-summary', 'html', 'cobertura'],
      reportsDirectory: 'coverage',
    },
  },
})
