# Nix packages

Public Nix packages maintained by IdleForge. GitHub Actions builds and tests the packages and publishes signed binaries to [Cachix](https://idleforge-packages.cachix.org).

| Package | Description |
| --- | --- |
| `devspace` | MCP server for local coding workspaces |
| `lan-mouse` | Input sharing with evdev emulation |
| `repository-quality` | Repository checks and Markdown prose tooling |

## Use

Enable the binary cache with Cachix, then run a package:

```bash
cachix use idleforge-packages
nix run github:idleforge/nix-packages#devspace -- --version
```

The cache publishes Linux x86_64 builds. Pin a release tag for reproducible use.

## Development

```bash
nix develop -c ./scripts/validate
nix flake check
```

## License

[MIT](LICENSE). Individual packages retain their upstream licenses.
