import type { Metadata } from "next";
import { IBM_Plex_Mono, IBM_Plex_Sans, Newsreader } from "next/font/google";
import { Suspense } from "react";
import { Providers } from "@/components/providers";
import { FocusOnNavigate } from "@/components/layout/focus-on-navigate";
import { HeaderFallback } from "@/components/layout/header";
import { SiteHeader } from "@/components/layout/site-header";
import { SkipLink } from "@/components/ui/skip-link";
import "./globals.css";

const newsreader = Newsreader({
  variable: "--font-newsreader",
  subsets: ["latin"],
  weight: ["400", "500"],
});

const plexSans = IBM_Plex_Sans({
  variable: "--font-plex-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
});

const plexMono = IBM_Plex_Mono({
  variable: "--font-plex-mono",
  subsets: ["latin"],
  weight: ["400", "500"],
});

export const metadata: Metadata = {
  title: { default: "GitWise", template: "%s · GitWise" },
  description:
    "Ask questions about any public GitHub repository and get answers that cite exact lines.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${newsreader.variable} ${plexSans.variable} ${plexMono.variable}`}
    >
      <body>
        <SkipLink />
        <Providers>
          <Suspense fallback={<HeaderFallback />}>
            <SiteHeader />
          </Suspense>
          <main id="main" tabIndex={-1}>
            {children}
          </main>
          <Suspense fallback={null}>
            <FocusOnNavigate />
          </Suspense>
        </Providers>
      </body>
    </html>
  );
}
