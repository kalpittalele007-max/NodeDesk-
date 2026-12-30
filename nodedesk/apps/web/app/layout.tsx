import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "NodeDesk — The AI Operations OS for Agencies",
  description:
    "Manage every client's AI operations from one platform: deploy workflows, supervise AI actions, resolve exceptions and measure outcomes.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
