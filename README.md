# Nix packages

Public Nix packages maintained by IdleForge. GitHub Actions builds and tests the packages and publishes signed binaries to [Cachix](https://idleforge-packages.cachix.org).

| Package | Description |
| --- | --- |
| [`devspace`](https://github.com/Waishnav/devspace) | MCP server for local coding workspaces |
| [`anki-connect-server`](https://github.com/glechic/anki-connect-server) | Headless Anki server with MCP tools and collection sync |
| [`lan-mouse`](https://github.com/feschber/lan-mouse) | Input sharing with evdev emulation |
| [`audezeforlinux`](https://github.com/junaydirfan/audezeforlinux) | CLI and interactive dashboard for Audeze Maxwell headsets |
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
