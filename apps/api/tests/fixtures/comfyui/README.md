ComfyUI API responses for the comfyui provider tests, written by hand in the shapes ComfyUI serves (the
dev box was unreachable when they were made, so they are not captures). `5c0f6a1e-rec0-...` is the prompt
id the fixtures use; `CLIENT` stands for the client id the test uses.

Checked against the dev box's ComfyUI 0.46.0 on 2026-12-10: `/system_stats`, `/upload/image`, `/queue`
and the `/prompt` validation error (HTTP 400 with `node_errors`) match. The WebSocket events and
`/history` were not checked live, because the built-in templates name model files the box does not have.
