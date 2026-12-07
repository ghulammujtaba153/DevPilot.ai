import type { Metadata } from "next";
import type { ReactNode } from "react";
import { FeedbackProvider } from "@/components/feedback";
import { SessionProvider } from "@/components/session";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "DevPilot AI", template: "%s · DevPilot AI" },
  description: "Turn labeled GitHub issues into reviewed, tested pull requests.",
  robots: { index: false, follow: false },
  icons: { icon: "/favicon.svg" },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen font-sans antialiased">
        <FeedbackProvider>
          <SessionProvider>{children}</SessionProvider>
        </FeedbackProvider>
      </body>
    </html>
  );
}
