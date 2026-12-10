import type { NextConfig } from "next";

const apiUrl = process.env.DINEFLOW_API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/dineflow/:path*", destination: `${apiUrl}/:path*` }];
  },
};

export default nextConfig;
