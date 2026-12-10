import type { Metadata, Viewport } from "next"
import localFont from "next/font/local"

import "./globals.css"
import { AppShell } from "@/components/app-shell"
import { DialogHost } from "@/components/dialogs"
import { ThemeProvider } from "@/components/theme-provider"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"

// Self-hosted variable fonts from @fontsource-variable: no font CDN at build or run time, so the
// static export stays reproducible and the app works offline.
const inter = localFont({
  src: "../node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2",
  variable: "--font-inter",
  weight: "100 900",
  display: "swap",
})
const grotesk = localFont({
  src: "../node_modules/@fontsource-variable/space-grotesk/files/space-grotesk-latin-wght-normal.woff2",
  variable: "--font-grotesk",
  weight: "300 700",
  display: "swap",
})
const jetbrains = localFont({
  src: "../node_modules/@fontsource-variable/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2",
  variable: "--font-jetbrains",
  weight: "100 800",
  display: "swap",
})

// Branding is a runtime setting: the shell reads app name and logo from /api/stats.
export const metadata: Metadata = {
  title: "NixNet Job Command",
  icons: { icon: "/favicon.svg", apple: "/logo.svg" },
  manifest: "/manifest.webmanifest",
}

export const viewport: Viewport = {
  themeColor: "#070707",
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
}

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html
      lang="en"
      data-njc-app="1"
      suppressHydrationWarning
      className={`dark antialiased ${inter.variable} ${grotesk.variable} ${jetbrains.variable}`}
    >
      <body className="font-sans">
        <ThemeProvider>
          <TooltipProvider>
            <AppShell>{children}</AppShell>
            <DialogHost />
            <Toaster />
          </TooltipProvider>
        </ThemeProvider>
      </body>
    </html>
  )
}
