export default {
  devIndicators: false,
  // Leave room for the multipart envelope around a 100 MiB media file.
  experimental: { cpus: 2, proxyClientMaxBodySize: "102mb" },
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination:
          (process.env.API_URL || "http://127.0.0.1:8000") + "/:path*",
      },
    ];
  },
};
