<!-- SPDX-License-Identifier: MIT-0 -->
# Studio provider plugin template

A starting point for connecting an image, video or audio vendor to Studio. MIT-0: copy it, rename it and
license your plugin however you like. The full walk-through is `docs/plugins/provider-guide.md` in the
Studio repository.

```bash
uv venv && uv pip install -e ../../packages/studio-plugin-sdk -e '.[test]'
uv run pytest            # the SDK's conformance kit, offline, against tests/cassettes/
```
