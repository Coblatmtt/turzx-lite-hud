# Security and privacy

- Use a standard Windows account for the HUD. The manager refuses to launch it with an elevated token. Only the built-in task and PnP utilities request elevation for specific maintenance actions.
- Leave `netmap_url` empty unless you control the endpoint. Prefer HTTPS. Never embed credentials or access tokens in the URL. Only the configured endpoint is polled. The renderer does not upload telemetry.
- Public screenshots should use `--demo` without `--use-config`. Live `--share` previews still contain load, traffic and capacity figures. Review them before sharing.
- Keep local configuration and the installation journal private. The latter includes paths and the prior vendor task state. Restore before moving the folder. Do not share raw diagnostics.
- Only run `--dev` in a trusted checkout. It reloads Python source. Only point `font_path` at a trusted, local font.
- The optional CLR temperature bridge is disabled by default. For an existing trusted local assembly, set `TURZX_CPU_TEMP_ENABLE=1`, `TURZX_CPU_TEMP_DLL` to its absolute local path, and `TURZX_CPU_TEMP_TYPE` to the type name. `TURZX_CPU_TEMP_METHOD` defaults to `QueryCpuTempDeciC`. The .NET Framework method must be static, accept one string and return tenths of a degree Celsius as an integer. This executes code in the HUD process when HWiNFO temperature is unavailable. Never enable an unverified bridge.

## Reporting a problem

Use GitHub's private vulnerability reporting feature if enabled on the repository. Otherwise open a minimal public issue requesting a private contact channel. Do not post sensitive details, private endpoint URLs, credentials, raw configuration or device identifiers in public issues.
