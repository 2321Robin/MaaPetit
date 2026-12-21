import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { isTauri } from '@/utils/paths';
import { hasCustomTitleBar } from './TopBarUpdateIndicator';

const imageTypes: Record<string, string> = {
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp',
  gif: 'image/gif', bmp: 'image/bmp', avif: 'image/avif',
};

export default function TileArtPage() {
  const { t } = useTranslation();
  const iframe = useRef<HTMLIFrameElement>(null);

  // The sandboxed document has its own CSS and cannot inspect the host DOM.
  function syncTheme() {
    const dark = document.documentElement.classList.contains('dark');
    iframe.current?.contentWindow?.postMessage({ type: 'tile-art:theme', dark }, '*');
  }

  useEffect(() => {
    const observer = new MutationObserver(syncTheme);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    syncTheme();
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!isTauri()) return;
    let disposed = false;
    let zone: { x: number; y: number; width: number; height: number } | undefined;
    const send = (message: object) => iframe.current?.contentWindow?.postMessage(message, '*');
    const syncZone = (event: MessageEvent) => {
      if (event.source !== iframe.current?.contentWindow || event.data?.type !== 'tile-art:drop-zone') return;
      const rect = event.data.rect;
      zone = rect && [rect.x, rect.y, rect.width, rect.height].every(Number.isFinite) ? rect : undefined;
    };
    window.addEventListener('message', syncZone);
    const listener = import('@tauri-apps/api/webview').then(({ getCurrentWebview }) =>
      getCurrentWebview().onDragDropEvent(({ payload }) => {
        if (disposed) return;
        if (payload.type === 'leave') {
          send({ type: 'tile-art:drop-active', active: false });
          return;
        }
        const frame = iframe.current;
        if (!frame || !zone) return;
        const outer = frame.getBoundingClientRect();
        const x = payload.position.x / window.devicePixelRatio;
        const y = payload.position.y / window.devicePixelRatio;
        const inside = document.elementFromPoint(x, y) === frame
          && x >= outer.left + zone.x && x < outer.left + zone.x + zone.width
          && y >= outer.top + zone.y && y < outer.top + zone.y + zone.height;
        send({ type: 'tile-art:drop-active', active: inside && payload.type !== 'drop' });
        if (!inside || payload.type !== 'drop') return;
        const path = payload.paths[0];
        if (!path) return;
        const name = path.split(/[\\/]/).pop() ?? '';
        const type = imageTypes[name.split('.').pop()?.toLowerCase() ?? ''];
        if (!type) {
          send({ type: 'tile-art:drop-error' });
          return;
        }
        void import('@tauri-apps/plugin-fs')
          .then(async ({ readFile }) => {
            const bytes = new Uint8Array(await readFile(path));
            if (!disposed) send({ type: 'tile-art:drop-file', file: new File([bytes], name, { type }) });
          })
          .catch(() => { if (!disposed) send({ type: 'tile-art:drop-error' }); });
      })).catch(() => undefined);
    return () => {
      disposed = true;
      window.removeEventListener('message', syncZone);
      void listener.then((stop) => stop?.());
    };
  }, []);

  return (
    <>
      {hasCustomTitleBar() ? (
        <div data-tauri-drag-region className="h-[calc(var(--mp-header-height,48px)+0.5rem)] shrink-0" />
      ) : <div className="h-2 shrink-0" />}
      <iframe
        ref={iframe}
        onLoad={syncTheme}
        title={t('tileArt.title')}
        src={`${import.meta.env.BASE_URL}petitbeads/index.html`}
        sandbox="allow-scripts allow-downloads allow-popups allow-popups-to-escape-sandbox"
        className="block min-h-0 w-full flex-1 border-0"
      />
    </>
  );
}
