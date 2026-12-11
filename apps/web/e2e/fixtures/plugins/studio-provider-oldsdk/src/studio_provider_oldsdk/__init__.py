# SPDX-License-Identifier: AGPL-3.0-or-later
"""A plugin written for a future SDK major: Studio must skip it and say why (e2e fixture, never shipped)."""


class OldSdkProvider:
    id = "oldsdk"
    label = "Old SDK provider"
    manifest = {"name": "oldsdk", "version": "0.9.0", "sdk": ">=2,<3", "licence": "Apache-2.0",
                "capabilities": ["image"], "model_licences": {}}

    def models(self) -> list:
        return []
