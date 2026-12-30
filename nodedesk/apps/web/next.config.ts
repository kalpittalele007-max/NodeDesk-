import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  images: { unoptimized: true },
  // `NEXT_OUTPUT=export npm run build` writes a static site into ./out that can
  // be dropped on Netlify (or any static host).
  ...(process.env.NEXT_OUTPUT === "export" ? { output: "export" as const, trailingSlash: true } : {}),
};

export default nextConfig;
