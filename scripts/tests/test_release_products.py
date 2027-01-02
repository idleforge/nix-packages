import subprocess
import tempfile
import unittest
from pathlib import Path
from scripts.release import Release, baseline_graph, graph


ROOT = Path(__file__).resolve().parents[2]


class ProductBoundaryTests(unittest.TestCase):
    def test_only_quality_follows_consumer_nixpkgs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repo"
            subprocess.run(["git", "init", "-q", root], check=True)

            def commit(pin):
                source = root.parent / pin
                source.mkdir()
                (source / "flake.nix").write_text(
                    '{ outputs = { self }: { id = "' + pin * 32 + '"; }; }'
                )
                (root / "flake.nix").write_text(f"""
                  {{
                    inputs.nixpkgs.url = "path:{source}";
                    outputs = {{ self, nixpkgs }}: {{
                      packages.linux.repository-quality.drvPath =
                        "/nix/store/${{nixpkgs.id}}-quality.drv";
                    }};
                  }}
                """)
                subprocess.run(["git", "add", "flake.nix"], cwd=root, check=True)
                subprocess.run(["nix", "flake", "lock"], cwd=root, check=True)
                subprocess.run(["git", "add", "flake.lock"], cwd=root, check=True)
                subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                                "commit", "-qm", pin], cwd=root, check=True)

            commit("a")
            base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            commit("b")
            current = graph(root)
            self.assertEqual(baseline_graph(root, Release("quality-v1.0.0", base)), current)
            self.assertNotEqual(baseline_graph(root, Release("v0.1.0", base)), current)

    def test_graph_tracks_declared_native_products(self):
        with tempfile.TemporaryDirectory(prefix="nixpkg-products-") as directory:
            root = Path(directory)
            subprocess.run(
                ["git", "-C", str(ROOT), "checkout-index", "--all", f"--prefix={root}/"],
                check=True,
            )
            products = graph(root)
            self.assertEqual(set(products), {"x86_64-linux", "aarch64-linux"})
            self.assertEqual(set(products["x86_64-linux"]), {
                "repository-quality", "devspace", "lan-mouse", "audezeforlinux", "anki-connect-server",
            })
            self.assertEqual(set(products["aarch64-linux"]), {
                "repository-quality",
            })

            def edit(path, transform):
                file = root / path
                original = file.read_text()
                changed = transform(original)
                self.assertNotEqual(original, changed)
                file.write_text(changed)
                try:
                    return graph(root)
                finally:
                    file.write_text(original)

            for name in (
                "scripts/validate",
                "nix/packages/devspace/check.mjs",
                "nix/packages/lan-mouse/check.py",
                "README.md",
            ):
                self.assertEqual(edit(name, lambda text: text + "\n"), products, name)

            for name, transform, affected in (
                ("nix/packages/repository-quality/markdown_prose.py", lambda text: text + "\n",
                 {"repository-quality"}),
                ("nix/packages/devspace.nix", lambda text: text.replace("1.1.1", "1.1.2"),
                 {"devspace"}),
                ("nix/packages/lan-mouse/evdev-emulation.patch", lambda text: text + "\n",
                 {"lan-mouse"}),
            ):
                modified = edit(name, transform)
                for system, outputs in products.items():
                    self.assertEqual(
                        {key for key in outputs if outputs[key] != modified[system][key]},
                        affected.intersection(outputs), (system, name),
                    )


if __name__ == "__main__":
    unittest.main()
