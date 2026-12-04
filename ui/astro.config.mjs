// @ts-check
import sitemap from '@astrojs/sitemap';
import { defineConfig } from 'astro/config';

// Served from GitHub Pages as a project site, so everything lives under /Veto/.
export default defineConfig({
  site: 'https://ritvikreddygangula.github.io',
  base: '/Veto',
  trailingSlash: 'always',
  integrations: [sitemap()],
  // The rules page shows ../policies/starter.yaml as it is.
  vite: { server: { fs: { allow: ['..'] } } },
});
