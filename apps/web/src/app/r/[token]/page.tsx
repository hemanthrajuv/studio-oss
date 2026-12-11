// SPDX-License-Identifier: AGPL-3.0-or-later
import type { Metadata } from "next";
import { GuestReview } from "@/components/review/GuestReview";

// The client review page of a link: public, no app chrome, never indexed, no referrer leaking the token.
export const metadata: Metadata = {
  title: "Review · Studio",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default async function Page({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <GuestReview token={token} />;
}
