// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { CardPage } from "@/components/preproduction/CardsPage";
import { ReferencesPanel } from "@/components/preproduction/ReferencesPanel";
import { useCan } from "@/lib/session/useCan";

const RESEARCHED = new Set(["character", "location", "prop"]);

export default function Page({ params }: { params: Promise<{ projectId: string; key: string }> }) {
  const { projectId, key } = use(params);
  const cardKey = decodeURIComponent(key);
  const canEdit = useCan("content.edit", projectId);
  return (
    <CardPage
      key={cardKey}
      projectId={projectId}
      cardKey={cardKey}
      side={(card) =>
        RESEARCHED.has(card.kind) && card.asset_id ? (
          <ReferencesPanel projectId={projectId} assetId={card.asset_id} assetName={card.title} canEdit={canEdit} refreshKey={card.approved_version_id} />
        ) : null
      }
    />
  );
}
