import { configureBkVisionCsrf } from './request/lib/csrf';

const sdkStaticUrl = 'https://staticfile.qq.com/bkvision/pbb9b207ba200407982a9bd3d3f2895d4/latest';
let sdkLoad: Promise<void> | undefined;

export const loadBkVisionSdk = async () => {
  configureBkVisionCsrf();
  // The SDK reads this path before it loads the first chart chunk.
  window.BK_STATIC_URL ||= sdkStaticUrl;
  if (window.BkVisionSDK) {
    return;
  }

  sdkLoad ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement('script');
    script.src = `${sdkStaticUrl}/main.js`;
    const onError = () => {
      script.remove();
      reject(new Error('Failed to load the BKVision SDK'));
    };
    script.onload = () => {
      if (window.BkVisionSDK) {
        resolve();
      } else {
        onError();
      }
    };
    script.onerror = onError;
    document.head.appendChild(script);
  }).catch((error) => {
    sdkLoad = undefined;
    throw error;
  });

  await sdkLoad;
};
