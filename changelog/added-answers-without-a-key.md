- `docs/upstream/OBSERVED.md` notes, with no task changed, that Quick Stats answers a call
  without a key with HTTP 401, and that the gateway in front of it refused one network with HTTP
  403, with a key and without one. No task sends a call without a key, since the package raises
  `ConfigError` before the request where `NASS_API_KEY` is not set. The gateway's 403 does reach
  a task's caller, as an `AuthError` that does not say that the key was refused.
  (https://github.com/xippios/sdk-usda-nass/issues/154)
