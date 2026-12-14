// @ts-check
import sitemap from '@astrojs/sitemap';
import { defineConfig } from 'astro/config';

// Served from Cloudflare at its own domain, from the root.
export default defineConfig({
  site: 'https://veto.ritvikreddy.dev',
  trailingSlash: 'always',
  integrations: [sitemap()],
  // High-contrast so code stays readable on the night blocks in both themes.
  markdown: { shikiConfig: { theme: 'github-dark-high-contrast' } },
  // The rules page shows ../policies/starter.yaml as it is.
  vite: { server: { fs: { allow: ['..'] } } },
});
