import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  testMatch: '**/test_scenario_*.ts',
  outputDir: 'test-results/artifacts',
  reporter: [['json', { outputFile: 'test-results/report.json' }]],
  workers: 1,
  use: {
    baseURL: process.env.ODOO_URL,
    trace: 'retain-on-failure',
  },
});
