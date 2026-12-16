/*
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on
  an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
  either express or implied. See the License for the
  specific language governing permissions and limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
*/
import fs from 'fs';
import crypto from 'node:crypto';
import Components from 'unplugin-vue-components/vite';
import { fileURLToPath, URL } from 'url';
import { defineConfig, loadEnv, type Plugin } from 'vite';
import VitePluginHtmlEnv from 'vite-plugin-html-env';
import monacoEditorPlugin from 'vite-plugin-monaco-editor';

import basicSsl from '@vitejs/plugin-basic-ssl';
import vue from '@vitejs/plugin-vue';
import vueJsx from '@vitejs/plugin-vue-jsx';

type HtmlEnvPluginOptions = {
  prefix?: string,
  suffix?: string,
  envPrefixes?: string,
};

// vite-plugin-html-env 旧版 API，Vite 5+ 需适配为 handler
const wrapHtmlEnvPlugin = (options: HtmlEnvPluginOptions) => {
  const plugin = VitePluginHtmlEnv(options);
  const { transformIndexHtml } = plugin as {
    transformIndexHtml?: {
      transform?: (html: string, ctx: unknown) => string,
      enforce?: 'pre' | 'post',
    },
  };

  if (transformIndexHtml?.transform) {
    return {
      ...plugin,
      transformIndexHtml: {
        ...(transformIndexHtml.enforce ? { order: transformIndexHtml.enforce } : {}),
        handler: transformIndexHtml.transform.bind(transformIndexHtml),
      },
    };
  }

  return plugin;
};

// 每次构建写入随机版本号。运行时轮询该文件，内容变化即提示刷新。
const staticVersionPlugin: Plugin = {
  name: 'audit-static-version',
  apply: 'build',
  generateBundle() {
    this.emitFile({
      type: 'asset',
      fileName: 'static_version.txt',
      source: crypto.randomBytes(16).toString('hex'),
    });
  },
};

const parseAllowedHosts = (raw: string | undefined) => {
  const source = (raw || '[]').trim().replace(/^\[|\]$/g, '');
  return source
    .split(',')
    .map(host => host.trim().replace(/^['"]|['"]$/g, ''))
    .filter(Boolean);
};

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const isDevelopment = mode === 'development';
  // 主工作区不设置该变量，端口仍是 8082。worktree 的 npm run dev 会注入。
  const worktreeDevPort = Number(process.env.WORKTREE_DEV_PORT);
  const devPort = Number.isInteger(worktreeDevPort) && worktreeDevPort > 0 ? worktreeDevPort : 8082;
  // 证书和允许的域名来自 .env.local，与其他 worktree 相同。
  const env = loadEnv(mode, fileURLToPath(new URL('.', import.meta.url)), 'AUDIT_');
  const allowedEnv = loadEnv(mode, fileURLToPath(new URL('.', import.meta.url)), 'ALLOWED_');
  const httpsCertPath = (env.AUDIT_DEV_HTTPS_CERT || '').trim();
  const httpsKeyPath = (env.AUDIT_DEV_HTTPS_KEY || '').trim();
  const useProvidedHttpsCert = httpsCertPath !== ''
    && httpsKeyPath !== ''
    && fs.existsSync(httpsCertPath)
    && fs.existsSync(httpsKeyPath);
  const projectRoot = fileURLToPath(new URL('.', import.meta.url));
  // node_modules 软链到主工作区。Vite 会拒绝 @fs 读取软链目标，样式请求变成 403。
  const sharedModules = fs.realpathSync(fileURLToPath(new URL('./node_modules', import.meta.url)));
  const allowedHosts = parseAllowedHosts(allowedEnv.ALLOWED_HOSTS);

  return {
    // logLevel: 'error',
    base: process.env.AUDIT_VITE_BUILD_BASE_DIR || '/',
    publicDir: 'static',
    plugins: [
      vue({
        template: {
          compilerOptions: {
            isCustomElement: tag => tag === 'bk-user-display-name',
          },
        },
        script: {
          defineModel: true,
        },
      }),
      vueJsx(),
      !useProvidedHttpsCert && basicSsl(),
      monacoEditorPlugin({}),
      isDevelopment && wrapHtmlEnvPlugin({
        prefix: '{{ ',
        suffix: ' }}',
        envPrefixes: 'AUDIT_',
      }),
      Components({
        dts: true,
        include: [/src\/components/],
      }),
      staticVersionPlugin,
    ].filter(_ => _),
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
        '@lib': fileURLToPath(new URL('./lib', import.meta.url)),
        '@service': fileURLToPath(new URL('./src/domain/service', import.meta.url)),
        '@model': fileURLToPath(new URL('./src/domain/model', import.meta.url)),
        '@components': fileURLToPath(new URL('./src/components', import.meta.url)),
        '@views': fileURLToPath(new URL('./src/views', import.meta.url)),
        '@hooks': fileURLToPath(new URL('./src/hooks', import.meta.url)),
        '@directives': fileURLToPath(new URL('./src/directives', import.meta.url)),
        '@router': fileURLToPath(new URL('./src/router', import.meta.url)),
        '@utils': fileURLToPath(new URL('./src/utils', import.meta.url)),
        '@css': fileURLToPath(new URL('./src/css', import.meta.url)),
        '@language': fileURLToPath(new URL('./src/language', import.meta.url)),
        '@images': fileURLToPath(new URL('./src/images', import.meta.url)),
      },
    },
    envPrefix: 'AUDIT_',
    optimizeDeps: {
      include: ['vue', 'vue-router', 'vue-i18n', 'mitt'],
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes('node_modules/vue/')
              || id.includes('node_modules/@vue/')
              || id.includes('node_modules/vue-router')
              || id.includes('node_modules/vue-i18n')) {
              return 'vue-vendor';
            }
          },
        },
      },
    },
    server: {
      fs: {
        allow: [projectRoot, sharedModules],
      },
      host: true,
      https: useProvidedHttpsCert
        ? {
          key: fs.readFileSync(httpsKeyPath),
          cert: fs.readFileSync(httpsCertPath),
        }
        : {},
      // HTTPS 下页面请求不校验 Host，WebSocket 仍校验。域名不在列表里时握手 400，页面会一直刷新。
      allowedHosts: allowedHosts.length > 0 ? allowedHosts : true,
      proxy: env.AUDIT_DEV_PROXY_TARGET
        ? {
          '/stag-api': {
            target: env.AUDIT_DEV_PROXY_TARGET.replace(/\/$/, ''),
            changeOrigin: true,
            secure: true,
            rewrite: (requestPath: string) => requestPath.replace(/^\/stag-api/, '') || '/',
          },
        }
        : undefined,
      ws: {
        protocol: 'wss',
        clientPort: devPort,
      },
      port: devPort,
      strictPort: true,
    },
  };
});
