# Phase 5.5: deep links (probed 2026-12-16): none work, nothing built
- Websocket `ed.apps.launch` (samsungtvws `run_app`): DEEP_LINK and even NATIVE_LAUNCH got no reply and launched nothing (tried with YouTube; DEEP_LINK also with Netflix).
- REST `POST /api/v2/applications/<id>` with `{"action_type":"DEEP_LINK","metaTag":...}` or `{"data":{"metaTag":...}}`: returns true, opens the app on its home screen, ignores the tag (YouTube).
- Prime Video and Disney+ were not tried: both routes already fail on the control. Netflix could not be judged past its profile screen anyway.
- YouTube links already play through Paste a link.
