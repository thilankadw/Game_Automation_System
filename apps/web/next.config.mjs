/** @type {import('next').NextConfig} */
const apiUrl = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

const nextConfig = {
  reactStrictMode: true,
  /**
   * Screenshots are proxied through the Next.js server so the browser loads
   * them from the page's own origin.
   *
   * `NEXT_PUBLIC_API_URL` is inlined at build time and often points at
   * localhost on a single-host deployment. Server components can still reach
   * that address, but a remote browser cannot, which leaves every thumbnail
   * broken. The fallback also means the proxy works without any public API
   * URL configured, because the API runs next to this server.
   */
  async rewrites() {
    return [
      {
        source: "/capture-preview/:path*",
        destination: `${apiUrl}/screenshot-capture/sessions/:path*`,
      },
      {
        source: "/screenshots/:path*",
        destination: `${apiUrl}/screenshots/:path*`,
      },
      {
        source: "/network-capture-preview/:path*",
        destination: `${apiUrl}/network-capture/sessions/:path*`,
      },
      {
        source: "/network-capture-desktop/:sessionId",
        destination: `${apiUrl}/network-capture/sessions/:sessionId/desktop`,
      },
      {
        source: "/web-extraction-desktop/:sessionId",
        destination: `${apiUrl}/game-catalog/scrapes/:sessionId/desktop`,
      },
      {
        source: "/web-extraction-window/:sessionId",
        destination: `${apiUrl}/game-catalog/scrapes/:sessionId/window`,
      },
      {
        source: "/network-capture-logs/:sessionId",
        destination: `${apiUrl}/network-capture/sessions/:sessionId/archive`,
      },
    ];
  },
};

export default nextConfig;
