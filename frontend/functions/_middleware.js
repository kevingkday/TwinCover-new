const CANONICAL_ORIGIN = 'https://twincover.com';

const ROUTE_META = {
  '/': {
    title: 'TwinCover — Commercial Policy Verification & Producer Copilot',
    description:
      'AI-accelerated policy schedule extraction, field verification, client-isolated RAG, and formal letter generation for commercial insurance brokers.',
    canonical: `${CANONICAL_ORIGIN}/`,
    robots: 'index, follow',
    noindex: false,
  },
  '/privacy': {
    title: 'Privacy Policy — TwinCover',
    description:
      'Learn how TwinCover collects, uses, stores, and protects commercial insurance brokerage and user identity data.',
    canonical: `${CANONICAL_ORIGIN}/privacy`,
    robots: 'index, follow',
    noindex: false,
  },
  '/terms': {
    title: 'Terms of Service — TwinCover',
    description:
      'Terms of Service governing access to and use of the TwinCover commercial insurance verification and producer copilot platform.',
    canonical: `${CANONICAL_ORIGIN}/terms`,
    robots: 'index, follow',
    noindex: false,
  },
};

const PATH_REDIRECTS = {
  '/privacy-policy': '/privacy',
  '/privacy-policy/': '/privacy',
  '/privacy/': '/privacy',
  '/terms-of-service': '/terms',
  '/terms-of-service/': '/terms',
  '/terms/': '/terms',
};

function getRouteMeta(pathname) {
  if (ROUTE_META[pathname]) {
    return ROUTE_META[pathname];
  }
  return {
    title: ROUTE_META['/'].title,
    description: ROUTE_META['/'].description,
    canonical: `${CANONICAL_ORIGIN}/`,
    robots: 'noindex, nofollow',
    noindex: true,
  };
}

export async function onRequest(context) {
  const url = new URL(context.request.url);
  const { hostname, pathname, search } = url;

  if (pathname.startsWith('/api/')) {
    return context.next();
  }

  // Consolidate www -> apex with a single 301 redirect
  if (hostname === 'www.twincover.com') {
    const targetPath = PATH_REDIRECTS[pathname] || pathname;
    return Response.redirect(`${CANONICAL_ORIGIN}${targetPath}${search}`, 301);
  }

  // Redirect alias / trailing-slash legal routes to canonical paths
  if (PATH_REDIRECTS[pathname]) {
    return Response.redirect(`${CANONICAL_ORIGIN}${PATH_REDIRECTS[pathname]}${search}`, 301);
  }

  const response = await context.next();
  const contentType = response.headers.get('content-type') || '';
  if (!contentType.includes('text/html')) {
    return response;
  }

  const meta = getRouteMeta(pathname);
  const rewriter = new HTMLRewriter()
    .on('title', {
      element(el) {
        el.setInnerContent(meta.title);
      },
    })
    .on('meta[name="description"]', {
      element(el) {
        el.setAttribute('content', meta.description);
      },
    })
    .on('meta[name="robots"]', {
      element(el) {
        el.setAttribute('content', meta.robots);
      },
    })
    .on('link[rel="canonical"]', {
      element(el) {
        el.setAttribute('href', meta.canonical);
      },
    })
    .on('meta[property="og:url"]', {
      element(el) {
        el.setAttribute('content', meta.canonical);
      },
    })
    .on('meta[property="og:title"]', {
      element(el) {
        el.setAttribute('content', meta.title);
      },
    })
    .on('meta[property="og:description"]', {
      element(el) {
        el.setAttribute('content', meta.description);
      },
    })
    .on('meta[name="twitter:title"]', {
      element(el) {
        el.setAttribute('content', meta.title);
      },
    })
    .on('meta[name="twitter:description"]', {
      element(el) {
        el.setAttribute('content', meta.description);
      },
    });

  const rewritten = rewriter.transform(response);
  if (meta.noindex) {
    const headers = new Headers(rewritten.headers);
    headers.set('X-Robots-Tag', 'noindex, nofollow');
    return new Response(rewritten.body, {
      status: rewritten.status,
      statusText: rewritten.statusText,
      headers,
    });
  }

  return rewritten;
}
