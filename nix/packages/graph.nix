{ lib, packages }:

let
  plan = builtins.fromJSON (builtins.readFile ../../release-units.json);
  systems = builtins.attrNames packages;
  variants = lib.concatMap (unit: map (variant: { inherit unit variant; }) unit.variants) plan.units;
  supported =
    { variant, ... }:
    variant.kind == "nix"
    && variant.origin == "first-party"
    && variant.systems != [ ]
    && lib.all (system: builtins.elem system systems) variant.systems;
in
assert plan.contract == "idleforge.release-units/v1";
assert variants != [ ] && lib.all supported variants;
lib.mapAttrs (
  system: outputs:
  let
    entries = builtins.filter (entry: builtins.elem system entry.variant.systems) variants;
    declared = map (entry: entry.variant.flake_output) entries;
    actual = builtins.attrNames (removeAttrs outputs [ "default" ]);
  in
  assert builtins.sort builtins.lessThan declared == actual;
  builtins.listToAttrs (
    map (
      { unit, variant }:
      {
        name = variant.flake_output;
        value = {
          unit = unit.id;
          variant = variant.name;
          derivation = outputs.${variant.flake_output}.drvPath;
        };
      }
    ) entries
  )
) packages
