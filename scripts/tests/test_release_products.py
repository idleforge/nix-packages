import json
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def graph(root):
    return json.loads(subprocess.check_output(
        ["nix", "eval", "--json", "--no-update-lock-file", f"path:{root}#lib.releaseProducts"],
        text=True,
    ))


class ProductBoundaryTests(unittest.TestCase):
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
                "nix-packages", "repository-quality", "devspace", "lan-mouse",
            })
            self.assertEqual(set(products["aarch64-linux"]), {
                "nix-packages", "repository-quality",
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
                ".idleforge/README.md",
            ):
                self.assertEqual(edit(name, lambda text: text + "\n"), products, name)

            for name, transform, affected in (
                ("nix/packages/repository-quality/markdown_prose.py", lambda text: text + "\n",
                 {"nix-packages", "repository-quality"}),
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
