// SPDX-License-Identifier: AGPL-3.0-or-later
import { PackEntryPage } from "@/components/learning/PackEntryPage";

export default async function Page({ params }: { params: Promise<{ pack: string; entry: string }> }) {
  const { pack, entry } = await params;
  return <PackEntryPage pack={decodeURIComponent(pack)} entry={decodeURIComponent(entry)} />;
}
