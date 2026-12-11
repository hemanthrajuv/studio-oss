// SPDX-License-Identifier: AGPL-3.0-or-later
import { Courier_Prime, IBM_Plex_Sans_Condensed, Newsreader } from "next/font/google";

// The three stacks from the design mock: UI, prose and screenplay.
export const fontUi = IBM_Plex_Sans_Condensed({
  weight: ["400", "500", "600", "700"],
  subsets: ["latin"],
  variable: "--font-ui",
  display: "swap",
});
export const fontProse = Newsreader({
  subsets: ["latin"],
  style: ["normal", "italic"],
  variable: "--font-prose",
  display: "swap",
});
export const fontScript = Courier_Prime({
  weight: ["400", "700"],
  subsets: ["latin"],
  variable: "--font-script",
  display: "swap",
});
