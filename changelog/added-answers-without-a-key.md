- `docs/upstream/OBSERVED.md` notes, with no task changed, that Quick Stats answers a call
  without a key with HTTP 401, and that the gateway in front of it refused one network with HTTP
  403, with a key and without one. Both reach a caller as `AuthError`, so one whose `status` is
  403 does not say that the key was refused.
  (https://github.com/xippios/sdk-usda-nass/issues/154)
