/** @type {import('next').NextConfig} */

const { buildSecurityHeaders } = require('./lib/csp')

const nextConfig = {
  async headers() {
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
    const isDev = process.env.NODE_ENV === 'development'
    return [
      {
        source: '/(.*)',
        headers: buildSecurityHeaders({ apiUrl, isDev }),
      },
    ]
  },
}

module.exports = nextConfig
