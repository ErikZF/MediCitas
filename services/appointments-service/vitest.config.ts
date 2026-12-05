import { configDefaults, defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    environment: 'node',
    // Integration files share one PostgreSQL instance and create/drop real databases.
    fileParallelism: false,
    include: ['tests/**/test.ts', 'tests/**/*.test.ts'],
    exclude: [
      ...configDefaults.exclude,
      '**/dist/**',
    ],
    restoreMocks: true,
  },
});
