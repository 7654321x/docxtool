import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import { resolve } from 'node:path';

const repositoryRoot = resolve(import.meta.dirname, '..', '..', '..');
const assetsDir = resolve(repositoryRoot, 'src', 'frontend', 'site', 'assets');

export default defineConfig({
  plugins: [vue()],
  define: {
    'process.env.NODE_ENV': JSON.stringify('production'),
  },
  build: {
    outDir: assetsDir,
    emptyOutDir: false,
    sourcemap: false,
    cssCodeSplit: false,
    lib: {
      entry: resolve(import.meta.dirname, 'src', 'main.js'),
      name: 'DocxToolFormatVue',
      formats: ['iife'],
      fileName: () => 'format-vue.js',
    },
    rollupOptions: {
      output: {
        assetFileNames(assetInfo) {
          return assetInfo.name?.endsWith('.css') ? 'format-vue.css' : 'format-vue-[name][extname]';
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.spec.js'],
  },
});
