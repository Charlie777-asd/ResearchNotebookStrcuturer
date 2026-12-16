import { inject } from '@vercel/analytics';

// Only the two public page names may leave the site. In particular, the
// workspace query can contain a local project ID. Never forward event data.
const path = location.pathname.replace(/\/index\.html$/, '/').replace(/\.html$/, '');
const publicPage = path === '/' || path === '/workspace';
const local = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);

// The client can add document.referrer independently of beforeSend. Drop
// visits with a detailed incoming referrer instead of forwarding its path.
function safeReferrer() {
  if (!document.referrer) return true;
  const ref = new URL(document.referrer);
  return ref.href === ref.origin + '/' || ref.href === location.origin + '/workspace';
}

if (publicPage && !local && location.protocol === 'https:' && !window.va && safeReferrer()) {
  inject({
    ...VERCEL_ANALYTICS_PATHS,
    mode: 'production',
    beforeSend({type}) {
      return type === 'pageview' ? {type, url: location.origin + path} : null;
    },
  });
}
