// SPDX-License-Identifier: AGPL-3.0-or-later
import type { Metadata } from "next";
import { fontProse, fontScript, fontUi } from "@/lib/fonts";
import { ToastProvider } from "@/components/Toast";
import "./globals.css";

export const metadata: Metadata = {
  title: "Studio",
  description: "An end-to-end film production app.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${fontUi.variable} ${fontProse.variable} ${fontScript.variable}`}>
      <body>
        <ToastProvider>{children}</ToastProvider>
      </body>
    </html>
  );
}
