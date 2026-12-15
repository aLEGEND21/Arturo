import type { Metadata, Viewport } from "next";
import { Barlow, Barlow_Condensed } from "next/font/google";
import { Toaster } from "sonner";
import { Nav } from "@/components/nav";
import { ThemeSync } from "@/components/theme-toggle";
import { THEME_COLOR, themeScript } from "@/lib/theme";
import "./globals.css";

const barlow = Barlow({
  variable: "--font-barlow",
  weight: ["400", "500", "700"],
  subsets: ["latin"],
});

const barlowCondensed = Barlow_Condensed({
  variable: "--font-barlow-condensed",
  weight: ["400", "600"],
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Arturo Dashboard",
  applicationName: "Arturo",
  description: "AI accountability assistant — task dashboard",
  // Home-screen name and standalone mode on iOS, which ignores most of the
  // manifest; the icon comes from app/apple-icon.png. Android reads the
  // manifest (app/manifest.ts) instead.
  appleWebApp: {
    capable: true,
    title: "Arturo",
    statusBarStyle: "default",
  },
  // `capable` above emits the modern mobile-web-app-capable tag, which iOS 17+
  // reads; older iOS only knows the apple- prefixed one.
  other: { "apple-mobile-web-app-capable": "yes" },
};

export const viewport: Viewport = {
  // These follow the system setting. A saved choice that differs from it is
  // applied to both tags by applyTheme() once the page is running.
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: THEME_COLOR.light },
    { media: "(prefers-color-scheme: dark)", color: THEME_COLOR.dark },
  ],
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${barlow.variable} ${barlowCondensed.variable} h-full`}
      // The inline script below adds data-theme before React hydrates.
      suppressHydrationWarning
    >
      <head>
        {/* Runs while the HTML is parsed, so the page never paints in the
            wrong theme. See lib/theme.ts. */}
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className="flex min-h-full flex-col">
        <ThemeSync />
        <Nav />
        <main className="mx-auto w-full max-w-[1280px] flex-1">{children}</main>
        <Toaster position="bottom-right" toastOptions={{ style: { borderRadius: 0 } }} />
      </body>
    </html>
  );
}
