import "./globals.css";
export const metadata = {
  title: "SocialPilot AI",
  description: "Manage publishing, conversations and customer leads",
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      {/* Grammarly can add attributes to the body before React hydrates. */}
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
